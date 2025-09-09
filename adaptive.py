# adaptive.py
import sqlite3, os, datetime, math, hashlib
from typing import Optional, List, Dict

DB = os.path.join(os.path.dirname(__file__), "tutor.db")

# Parameters (tuneable)
ALPHA = 0.12   # learning increment for mastery
BETA  = 0.18   # decrement for mistakes
EXPECTED_TIME = {"easy": 12.0, "medium": 25.0, "hard": 45.0}
PACE_SLOW = 1.4
PACE_FAST = 0.7


def get_conn():
    return sqlite3.connect(DB, check_same_thread=False)


def init_adaptive_tables():
    conn = get_conn()
    cur = conn.cursor()
    cur.executescript("""
    CREATE TABLE IF NOT EXISTS mastery (
      id INTEGER PRIMARY KEY AUTOINCREMENT,
      learner_id INTEGER,
      subject TEXT,
      topic TEXT,
      mastery REAL DEFAULT 0.15,
      last_updated TEXT,
      UNIQUE(learner_id, subject, topic)
    );
    CREATE TABLE IF NOT EXISTS reviews (
      id INTEGER PRIMARY KEY AUTOINCREMENT,
      question_text TEXT,
      learner_id INTEGER,
      session_id INTEGER,
      q_hash TEXT,
      repetitions INTEGER DEFAULT 0,
      efactor REAL DEFAULT 2.5,
      interval_days INTEGER DEFAULT 1,
      due_date TEXT,
      last_result INTEGER,
      language TEXT
    );
    """)
    conn.commit()
    conn.close()


def get_mastery(conn, learner_id: int, subject: str, topic: Optional[str] = None) -> float:
    cur = conn.cursor()
    cur.execute(
        "SELECT mastery FROM mastery WHERE learner_id=? AND subject=? AND (topic IS ? OR topic=?)",
        (learner_id, subject, topic, topic)
    )
    row = cur.fetchone()
    if row and row[0] is not None:
        return float(row[0])
    return 0.15


def set_mastery(conn, learner_id: int, subject: str, new_mastery: float, topic: Optional[str] = None):
    cur = conn.cursor()
    now = datetime.datetime.utcnow().isoformat()
    safe_mastery = float(new_mastery if new_mastery is not None else 0.15)
    cur.execute("""
      INSERT INTO mastery (learner_id, subject, topic, mastery, last_updated)
      VALUES (?,?,?,?,?)
      ON CONFLICT(learner_id, subject, topic) DO UPDATE
      SET mastery=excluded.mastery, last_updated=excluded.last_updated
    """, (learner_id, subject, topic, safe_mastery, now))
    conn.commit()


def update_mastery_after_attempt(
    conn,
    learner_id: int,
    subject: str,
    correct: bool,
    topic: Optional[str],
    response_time: Optional[float],
    difficulty: str
) -> float:
    """
    Update learner mastery after an attempt.
    Always returns a float mastery score between 0.01 and 0.999.
    """

    # Ensure response_time is valid
    if response_time is None or not isinstance(response_time, (int, float)):
        response_time = EXPECTED_TIME.get(difficulty, 20.0)

    # Current mastery (default 0.15)
    old = get_mastery(conn, learner_id, subject, topic) or 0.15

    # Expected time safeguard
    expected = EXPECTED_TIME.get(difficulty, 20.0)
    pace_ratio = response_time / max(expected, 1.0)

    # Update logic
    if correct:
        factor = ALPHA * (1.0 if pace_ratio <= 1.2 else 0.6)
        new = old + factor * (1 - old)
    else:
        penalty = BETA * (1.2 if pace_ratio > 1.4 else 1.0)
        new = max(0.0, old - penalty * old)

    # Clamp mastery between 0.01 and 0.999
    new = float(max(0.01, min(0.999, new)))

    # Save to DB
    set_mastery(conn, learner_id, subject, new, topic)

    return new


def record_review_result(conn, question_hash: str, learner_id: int, session_id: int,
                         correct: bool, response_time: float, difficulty: str, language: str):
    cur = conn.cursor()
    # ✅ fixed SQL bug (added missing ?)
    cur.execute(
        "SELECT id,repetitions,efactor,interval_days FROM reviews WHERE q_hash=? AND learner_id=?",
        (question_hash, learner_id)
    )
    row = cur.fetchone()

    if not row:
        now = datetime.datetime.utcnow().date()
        cur.execute("""
            INSERT INTO reviews (question_text, learner_id, session_id, q_hash,
                                 repetitions, efactor, interval_days, due_date, last_result, language)
            VALUES (?,?,?,?,?,?,?,?,?,?)
        """, ("", learner_id, session_id, question_hash, 0, 2.5, 1,
              (now + datetime.timedelta(days=1)).isoformat(), int(correct), language))
        conn.commit()
        cur.execute(
            "SELECT id,repetitions,efactor,interval_days FROM reviews WHERE q_hash=? AND learner_id=?",
            (question_hash, learner_id)
        )
        row = cur.fetchone()

    rid, reps, ef, interval = row
    q = 5 if correct else 2

    pace_ratio = response_time / max(EXPECTED_TIME.get(difficulty, 20.0), 1.0)
    if not correct and pace_ratio > 1.4:
        q = 1

    if q >= 3:
        reps += 1
        if reps == 1:
            interval = 1
        elif reps == 2:
            interval = 6
        else:
            interval = max(1, round(interval * ef))
        ef = max(1.3, ef + (0.1 - (5 - q) * (0.08 + (5 - q) * 0.02)))
    else:
        reps = 0
        interval = 1

    due = (datetime.datetime.utcnow().date() + datetime.timedelta(days=int(interval))).isoformat()
    cur.execute("""
        UPDATE reviews
        SET repetitions=?, efactor=?, interval_days=?, due_date=?, last_result=?
        WHERE id=?
    """, (reps, ef, interval, due, int(correct), rid))
    conn.commit()


def get_due_reviews(conn, learner_id: int, limit=10):
    today = datetime.datetime.utcnow().date().isoformat()
    cur = conn.cursor()
    cur.execute("""
        SELECT id, q_hash, due_date
        FROM reviews
        WHERE learner_id=? AND due_date<=?
        ORDER BY due_date ASC LIMIT ?
    """, (learner_id, today, limit))
    return cur.fetchall()


def select_adaptive_questions(conn, learner_id: int, subject: str, n: int, language: str = 'en'):
    from core import load_local_bank
    bank = load_local_bank()
    out = []

    # 1) Due reviews
    due = get_due_reviews(conn, learner_id, limit=n)
    for (rid, qh, due_date) in due:
        out.append({"q_hash": qh})
        if len(out) >= n:
            break

    # 2) Fill with new questions
    if len(out) < n:
        subj_bank = bank.get(subject, {})
        lang_bank = subj_bank.get(language) or subj_bank.get('en', {})
        for diff in ['easy', 'medium', 'hard']:
            items = lang_bank.get(diff, [])
            for it in items:
                if len(out) >= n:
                    break
                qh = hashlib.sha1(it['question'].encode('utf-8')).hexdigest()
                out.append({
                    "question": it['question'],
                    "options": it['options'],
                    "answer_index": it['answer_index'],
                    "explanation": it.get('explanation', ''),
                    "difficulty": diff,
                    "language": language,
                    "q_hash": qh,
                    "hints": it.get("hints")
                })
            if len(out) >= n:
                break

    return out[:n]
