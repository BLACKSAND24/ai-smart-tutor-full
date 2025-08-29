# app.py
import os, json, time, hashlib, datetime
import streamlit as st
from core import get_questions, next_difficulty, load_local_bank
from db import init_db, get_or_create_learner, create_session, add_question, record_attempt, finalize_session, learner_stats, list_learners, export_csv
from adaptive import init_adaptive_tables, update_mastery_after_attempt, record_review_result, select_adaptive_questions, get_conn

# Initialize DB and adaptive tables
conn = init_db()
init_adaptive_tables()

st.set_page_config(page_title="AI Smart Tutor", page_icon="📚", layout="centered")
st.title("📚 AI Smart Tutor – Africa-first (Adaptive)")
st.caption("Adaptive quizzes with instant feedback. Works online or offline.")

with st.sidebar:
    st.header("Settings")
    offline = st.toggle("Offline Mode (use local bank)", value=not bool(os.getenv("OPENAI_API_KEY")))
    st.write("OpenAI key set:" , "✅" if os.getenv("OPENAI_API_KEY") else "❌")
    lang = st.selectbox("Language", ["English", "Luganda", "Swahili"])
    lang_code = {'English':'en','Luganda':'lg','Swahili':'sw'}[lang]
    st.markdown("---")
    st.header("Teacher Tools")
    if st.button("Run DB Migration / Ensure Schema"):
        st.success("DB schema ensured (run on server startup).")

name = st.text_input("Your name", value="Guest")
subject = st.selectbox("Choose subject", ["Math Fundamentals", "Python Basics", "African History Basics"])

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

col1, col2 = st.columns(2)
with col1:
    n_questions = st.number_input("Questions this round", 1, 10, 5)
with col2:
    st.info(f"Current difficulty: **{st.session_state.difficulty}**")

# Start Quiz (uses adaptive selection)
if st.button("Start Quiz", type="primary"):
    learner_id = get_or_create_learner(conn, name)
    sess_id = create_session(conn, learner_id, subject, st.session_state.difficulty, lang_code)
    st.session_state.session_id = sess_id
    # adaptive selection
    qdicts = select_adaptive_questions(get_conn(), learner_id, subject, int(n_questions), language=lang_code)
    # normalize to objects similar to MCQ
    st.session_state.q_pack = []
    st.session_state.q_ids = []
    for idx, q in enumerate(qdicts):
        if 'question' in q:
            question = q['question']
            options = q['options']
            answer_index = q['answer_index']
            explanation = q.get('explanation','')
            hints = q.get('hints')
            difficulty = q.get('difficulty','easy')
            q_hash = q.get('q_hash') or hashlib.sha1(question.encode('utf-8')).hexdigest()
        else:
            q_hash = q.get('q_hash')
            bank = load_local_bank()
            found = None
            for subj in bank.values():
                for lang_block in subj.values():
                    for diff_list in lang_block.values():
                        for it in diff_list:
                            if hashlib.sha1(it['question'].encode('utf-8')).hexdigest() == q_hash:
                                found = it
                                break
                        if found: break
                    if found: break
                if found: break
            if found:
                question = found['question']
                options = found['options']
                answer_index = found['answer_index']
                explanation = found.get('explanation','')
                hints = found.get('hints')
                difficulty = 'easy'
            else:
                question = "Question not found (placeholder)"
                options = ["A","B","C","D"]
                answer_index = 0
                explanation = ""
                hints = None
                difficulty = 'easy'
        qid = add_question(conn, st.session_state.session_id, idx, question, json.dumps(options), answer_index, explanation, lang_code, hints)
        st.session_state.q_ids.append(qid)
        st.session_state.q_pack.append({"question":question,"options":options,"answer_index":answer_index,"explanation":explanation,"difficulty":difficulty,"hints":hints,"q_hash":q_hash})
    st.session_state.q_cursor = 0
    st.success("Quiz started! Scroll down to answer.")

# Quiz flow with response timing, adaptive updates, and hints
if st.session_state.session_id and st.session_state.q_pack:
    i = st.session_state.q_cursor
    if i < len(st.session_state.q_pack):
        q = st.session_state.q_pack[i]
        st.subheader(f"Question {i+1} / {len(st.session_state.q_pack)}")
        st.write(q['question'])
        choice = st.radio("Choose one:", options=list(range(len(q['options']))), format_func=lambda k: q['options'][k], index=None)
        if st.session_state.q_shown_at is None:
            st.session_state.q_shown_at = time.time()
        hint_count_key = f"hint_count_{i}"
        if hint_count_key not in st.session_state:
            st.session_state[hint_count_key] = 0
        if q.get('hints'):
            if st.button("Need a hint? (uses hint level)", key=f"hintbtn_{i}"):
                st.session_state[hint_count_key] += 1
                level = min(st.session_state[hint_count_key], len(q['hints']))
                st.info(f"Hint {level}: {q['hints'][level-1]}")
        if st.button("Submit Answer", key=f"submit_{i}"):
            if choice is None:
                st.warning("Please select an option.")
            else:
                response_time = time.time() - (st.session_state.q_shown_at or time.time())
                correct = 1 if choice == q['answer_index'] else 0
                record_attempt(conn, st.session_state.q_ids[i], int(choice), correct)
                learner_id = get_or_create_learner(conn, name)
                new_mastery = update_mastery_after_attempt(get_conn(), learner_id, subject, bool(correct), None, response_time, q['difficulty'])
                record_review_result(get_conn(), q['q_hash'], learner_id, st.session_state.session_id, bool(correct), response_time, q['difficulty'], lang_code)
                if correct:
                    st.success("✅ Correct!")
                else:
                    st.error("❌ Incorrect.")
                with st.expander("Explanation"):
                    st.write(q['explanation'] or "No explanation available.")
                with st.expander("Mastery Update"):
                    st.write(f"Updated mastery for subject: {new_mastery:.2f}")
                st.session_state.q_shown_at = None
                if st.button("Next ▶", key=f"next_{i}"):
                    st.session_state.q_cursor += 1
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
            st.rerun()

st.divider()
st.header("📊 Progress Dashboard")
if name:
    learner_id = get_or_create_learner(conn, name)
    rows = learner_stats(conn, learner_id)
    if rows:
        import pandas as pd
        df = pd.DataFrame(rows, columns=["Subject","Difficulty","Language","Avg Accuracy","Sessions"])
        df["Avg Accuracy"] = (df["Avg Accuracy"]*100).round(1).astype(str) + "%"
        st.dataframe(df, use_container_width=True)
    else:
        st.caption("No sessions yet. Start a quiz above.")

# Teacher dashboard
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
