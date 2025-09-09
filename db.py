# db.py
import sqlite3, os, json, datetime, csv
DB_PATH = os.path.join(os.path.dirname(__file__), 'tutor.db')

SCHEMA = """
PRAGMA foreign_keys=ON;

CREATE TABLE IF NOT EXISTS learners (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT UNIQUE
);

CREATE TABLE IF NOT EXISTS sessions (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  learner_id INTEGER,
  subject TEXT,
  difficulty TEXT,
  language TEXT,
  started_at TEXT DEFAULT CURRENT_TIMESTAMP,
  score INTEGER DEFAULT 0,
  total INTEGER DEFAULT 0,
  FOREIGN KEY (learner_id) REFERENCES learners(id)
);

CREATE TABLE IF NOT EXISTS questions (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  session_id INTEGER,
  q_index INTEGER,
  question TEXT,
  options TEXT,
  answer_index INTEGER,
  explanation TEXT,
  language TEXT,
  hints TEXT,
  FOREIGN KEY (session_id) REFERENCES sessions(id)
);

CREATE TABLE IF NOT EXISTS attempts (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  question_id INTEGER,
  chosen_index INTEGER,
  correct INTEGER,
  answered_at TEXT DEFAULT CURRENT_TIMESTAMP,
  FOREIGN KEY (question_id) REFERENCES questions(id)
);
"""

def get_conn():
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    return conn

def init_db():
    conn = get_conn()
    cur = conn.cursor()
    cur.executescript(SCHEMA)
    conn.commit()
    return conn

def get_or_create_learner(conn, name: str) -> int:
    cur = conn.cursor()
    cur.execute("INSERT OR IGNORE INTO learners(name) VALUES(?)", (name.strip(),))
    conn.commit()
    cur.execute("SELECT id FROM learners WHERE name=?", (name.strip(),))
    return cur.fetchone()[0]

def create_session(conn, learner_id: int, subject: str, difficulty: str, language: str) -> int:
    cur = conn.cursor()
    cur.execute(
        "INSERT INTO sessions(learner_id, subject, difficulty, language) VALUES(?,?,?,?)",
        (learner_id, subject, difficulty, language)
    )
    conn.commit()
    return cur.lastrowid

def add_question(conn, session_id: int, q_index: int, question: str, options: str, answer_index: int, explanation: str, language: str, hints: str = None) -> int:
    cur = conn.cursor()
    cur.execute(
        "INSERT INTO questions(session_id, q_index, question, options, answer_index, explanation, language, hints) VALUES(?,?,?,?,?,?,?,?)",
        (session_id, q_index, question, options, answer_index, explanation, language, json.dumps(hints) if hints else None)
    )
    conn.commit()
    return cur.lastrowid

def record_attempt(conn, question_id: int, chosen_index: int, correct: int):
    cur = conn.cursor()
    cur.execute(
        "INSERT INTO attempts(question_id, chosen_index, correct) VALUES(?,?,?)",
        (question_id, chosen_index, correct)
    )
    conn.commit()

def finalize_session(conn, session_id: int):
    cur = conn.cursor()
    cur.execute("SELECT id, answer_index FROM questions WHERE session_id=? ORDER BY q_index", (session_id,))
    questions = cur.fetchall()
    score = 0
    for (qid, answer_index) in questions:
        cur.execute("SELECT chosen_index FROM attempts WHERE question_id=? ORDER BY id DESC LIMIT 1", (qid,))
        row = cur.fetchone()
        if row and row[0] == answer_index:
            score += 1
    total = len(questions)
    cur.execute("UPDATE sessions SET score=?, total=? WHERE id=?", (score, total, session_id))
    conn.commit()
    return score, total

def learner_stats(conn, learner_id: int):
    cur = conn.cursor()
    cur.execute("SELECT subject, difficulty, language, AVG(CAST(score AS REAL)/total) as acc, COUNT(*) FROM sessions WHERE learner_id=? AND total>0 GROUP BY subject, difficulty, language", (learner_id,))
    return cur.fetchall()

# Additional helpers for teacher dashboard
def list_learners(conn):
    cur = conn.cursor()
    cur.execute("SELECT id, name FROM learners ORDER BY name")
    return cur.fetchall()

def mastery_overview(conn):
    try:
        cur = conn.cursor()
        cur.execute("SELECT learner_id, subject, topic, mastery, last_updated FROM mastery ORDER BY learner_id")
        return cur.fetchall()
    except Exception:
        return []

def export_csv(conn, out_path):
    rows = []
    cur = conn.cursor()
    cur.execute("SELECT l.name, s.subject, s.difficulty, s.language, s.score, s.total, s.started_at FROM sessions s JOIN learners l ON s.learner_id=l.id ORDER BY s.started_at DESC")
    rows = cur.fetchall()
    with open(out_path, 'w', encoding='utf-8', newline='') as f:
        writer = csv.writer(f)
        writer.writerow(['learner','subject','difficulty','language','score','total','started_at'])
        for r in rows:
            writer.writerow(r)
    return out_path
