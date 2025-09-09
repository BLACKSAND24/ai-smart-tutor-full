# =================== app.py ===================
import os, json, time, hashlib, datetime, logging
import streamlit as st
import pandas as pd

from core import get_questions, next_difficulty, load_local_bank
from db import (
    init_db, get_or_create_learner, create_session, add_question, record_attempt,
    finalize_session, learner_stats, list_learners, export_csv
)
from adaptive import (
    init_adaptive_tables, update_mastery_after_attempt, record_review_result,
    select_adaptive_questions, get_conn
)

# Configure logging
logging.basicConfig(level=logging.INFO, format="%(asctime)s | %(levelname)s | %(message)s")

# Initialize DB and adaptive tables
conn = init_db()
init_adaptive_tables()

st.set_page_config(page_title="AI Smart Tutor", page_icon="📚", layout="centered")
st.title("📚 AI Smart Tutor – Africa-first (Adaptive)")
st.caption("Adaptive quizzes with instant feedback. Works online or offline.")

# ---------------- Sidebar ----------------
with st.sidebar:
    st.header("Settings")
    offline = st.toggle("Offline Mode (use local bank)", value=not bool(os.getenv("OPENAI_API_KEY")))
    st.write("OpenAI key set:", "✅" if os.getenv("OPENAI_API_KEY") else "❌")
    lang = st.selectbox("Language", ["English", "Luganda", "Swahili"])
    lang_code = {"English": "en", "Luganda": "lg", "Swahili": "sw"}[lang]
    st.markdown("---")
    st.header("Teacher Tools")
    if st.button("Run DB Migration / Ensure Schema"):
        st.success("DB schema ensured (run on server startup).")

# ---------------- Learner & Subject Setup ----------------
name = st.text_input("Your name", value="Guest")
subject_list = ["Math Fundamentals", "Python Basics", "African History Basics"]
subject = st.selectbox("Choose subject", subject_list)

# Push-down menu to switch subject mid-session
selected_subject = st.selectbox(
    "Switch Subject",
    subject_list,
    index=subject_list.index(subject)
)

def clear_answer_state_for_pack():
    pack_len = len(st.session_state.q_pack) if st.session_state.q_pack else 0
    for i in range(pack_len):
        for key in [f"answered_{i}", f"result_{i}", f"mastery_{i}", f"hint_count_{i}", f"choice_{i}"]:
            st.session_state.pop(key, None)

# Reset session if subject changed
if selected_subject != subject:
    st.session_state.session_id = None
    st.session_state.q_pack = []
    st.session_state.q_cursor = 0
    st.session_state.q_ids = []
    st.session_state.q_shown_at = None
    st.session_state.difficulty = "easy"
    clear_answer_state_for_pack()
    st.rerun()
subject = selected_subject

# ---------------- Session State ----------------
if "difficulty" not in st.session_state:
    st.session_state.difficulty = "easy"
if "session_id" not in st.session_state:
    st.session_state.session_id = None
if "q_pack" not in st.session_state:
    st.session_state.q_pack = []
if "q_cursor" not in st.session_state:
    st.session_state.q_cursor = 0
if "q_ids" not in st.session_state:
    st.session_state.q_ids = []
if "q_shown_at" not in st.session_state:
    st.session_state.q_shown_at = None
if "auto_advance_trigger" not in st.session_state:
    st.session_state.auto_advance_trigger = None

col1, col2 = st.columns(2)
with col1:
    n_questions = st.number_input("Questions this round", 1, 10, 5)
with col2:
    st.info(f"Current difficulty: **{st.session_state.difficulty}**")

# ---------------- Start Quiz ----------------
if st.button("Start Quiz", type="primary"):
    learner_id = get_or_create_learner(conn, name)
    sess_id = create_session(conn, learner_id, subject, st.session_state.difficulty, lang_code)
    st.session_state.session_id = sess_id
    qdicts = select_adaptive_questions(get_conn(), learner_id, subject, int(n_questions), language=lang_code)
    st.session_state.q_pack, st.session_state.q_ids = [], []

    for idx, q in enumerate(qdicts):
        if "question" in q:
            question, options, answer_index = q["question"], q["options"], q["answer_index"]
            explanation, hints = q.get("explanation", ""), q.get("hints")
            difficulty = q.get("difficulty", "easy")
            q_hash = q.get("q_hash") or hashlib.sha1(question.encode("utf-8")).hexdigest()
        else:
            q_hash = q.get("q_hash")
            bank = load_local_bank()
            found = None
            for subj in bank.values():
                for lang_block in subj.values():
                    for diff_list in lang_block.values():
                        for it in diff_list:
                            if hashlib.sha1(it["question"].encode("utf-8")).hexdigest() == q_hash:
                                found = it
                                break
                        if found: break
                    if found: break
                if found: break
            if found:
                question, options, answer_index = found["question"], found["options"], found["answer_index"]
                explanation, hints, difficulty = found.get("explanation", ""), found.get("hints"), "easy"
            else:
                question, options, answer_index = "Question not found (placeholder)", ["A", "B", "C", "D"], 0
                explanation, hints, difficulty = "", None, "easy"

        qid = add_question(conn, st.session_state.session_id, idx, question, json.dumps(options), answer_index, explanation, lang_code, hints)
        st.session_state.q_ids.append(qid)
        st.session_state.q_pack.append({
            "question": question, "options": options, "answer_index": answer_index,
            "explanation": explanation, "difficulty": difficulty, "hints": hints, "q_hash": q_hash
        })

    st.session_state.q_cursor, st.session_state.q_shown_at = 0, None
    st.session_state.auto_advance_trigger = None
    clear_answer_state_for_pack()
    st.success("Quiz started! Scroll down to answer.")

# ---------------- Quiz Flow ----------------
if st.session_state.session_id and st.session_state.q_pack:
    i, total_q = st.session_state.q_cursor, len(st.session_state.q_pack)
    if i < total_q:
        q = st.session_state.q_pack[i]
        st.subheader(f"Question {i+1} / {total_q}")
        st.progress((i) / total_q)
        st.write(q["question"])

        choice_key = f"choice_{i}"
        choice = st.radio("Choose one:", options=list(range(len(q["options"]))),
                          format_func=lambda k: q["options"][k], index=None, key=choice_key)

        if st.session_state.q_shown_at is None:
            st.session_state.q_shown_at = time.time()

        hint_count_key = f"hint_count_{i}"
        if hint_count_key not in st.session_state:
            st.session_state[hint_count_key] = 0
        if q.get("hints"):
            if st.button("Need a hint?", key=f"hintbtn_{i}"):
                st.session_state[hint_count_key] += 1
                level = min(st.session_state[hint_count_key], len(q["hints"]))
                st.info(f"Hint {level}: {q['hints'][level-1]}")

        if st.button("Submit Answer", key=f"submit_{i}"):
            if choice is None:
                st.warning("Please select an option.")
            else:
                response_time = time.time() - (st.session_state.q_shown_at or time.time())
                correct = 1 if choice == q["answer_index"] else 0
                record_attempt(conn, st.session_state.q_ids[i], int(choice), correct)
                learner_id = get_or_create_learner(conn, name)
                safe_response_time = response_time if isinstance(response_time, (int, float)) else 20.0

                # mastery update
                new_mastery = update_mastery_after_attempt(
                    get_conn(), learner_id, subject, bool(correct), None, safe_response_time, q["difficulty"]
                )
                logging.info(f"[Mastery Update] Learner={name}, Subject={subject}, New={new_mastery:.3f}")

                record_review_result(get_conn(), q["q_hash"], learner_id, st.session_state.session_id,
                                     bool(correct), safe_response_time, q["difficulty"], lang_code)

                st.session_state[f"answered_{i}"] = True
                st.session_state[f"result_{i}"] = bool(correct)
                st.session_state[f"mastery_{i}"] = float(new_mastery)
                st.session_state.q_shown_at = None
                st.session_state.auto_advance_trigger = time.time()
                st.rerun()

        if st.session_state.get(f"answered_{i}", False):
            correct_flag = st.session_state.get(f"result_{i}", False)
            mastery_val = st.session_state.get(f"mastery_{i}", None)
            if correct_flag:
                st.success("✅ Correct!")
            else:
                st.error("❌ Incorrect.")
            with st.expander("Explanation"):
                st.write(q.get("explanation") or "No explanation available.")
            with st.expander("Mastery Update"):
                if mastery_val is not None:
                    st.metric("📈 Mastery Level", f"{mastery_val*100:.1f} %")
                else:
                    st.write("Updated mastery: N/A")

            if st.session_state.auto_advance_trigger:
                if time.time() - st.session_state.auto_advance_trigger > 2.0:
                    st.session_state.q_cursor += 1
                    st.session_state.auto_advance_trigger = None
                    st.rerun()

            if st.button("Next ▶", key=f"next_{i}"):
                st.session_state.q_cursor += 1
                st.session_state.auto_advance_trigger = None
                st.rerun()
    else:
        score, total = finalize_session(conn, st.session_state.session_id)
        st.success(f"Round complete! Score: {score}/{total}")
        old = st.session_state.difficulty
        st.session_state.difficulty = next_difficulty(old, score, total)
        st.info(f"Next round difficulty: **{st.session_state.difficulty}** (was {old})")
        if st.button("Start Next Round"):
            st.session_state.session_id = None
            st.session_state.q_pack = []
            st.session_state.q_cursor = 0
            st.session_state.q_ids = []
            st.session_state.q_shown_at = None
            clear_answer_state_for_pack()
            st.rerun()

# ---------------- Dashboard ----------------
st.divider()
st.header("📊 Progress Dashboard")
if name:
    learner_id = get_or_create_learner(conn, name)
    rows = learner_stats(conn, learner_id)
    if rows:
        df = pd.DataFrame(rows, columns=["Subject", "Difficulty", "Language", "Avg Accuracy", "Sessions"])
        df["Avg Accuracy"] = (df["Avg Accuracy"]*100).round(1).astype(str) + "%"
        st.dataframe(df, use_container_width=True)
    else:
        st.caption("No sessions yet. Start a quiz above.")

# ---------------- Teacher Dashboard ----------------
st.divider()
if st.checkbox("Show Teacher Dashboard"):
    st.header("👩‍🏫 Teacher Dashboard")
    learners = list_learners(conn)
    st.write("Learners:", learners)
    if st.button("Export sessions CSV"):
        out = export_csv(conn, os.path.join(os.path.dirname(__file__), "sessions_export.csv"))
        st.success(f"Exported to {out}")
    st.subheader("Mastery Overview")
    try:
        from db import mastery_overview
        rows = mastery_overview(conn)
        st.write(rows[:200])
    except Exception as e:
        st.write("No mastery table yet or error:", e)

st.caption("Built for low-bandwidth classrooms. Add more questions in local_bank.json.")
