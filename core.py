# core.py
import os, json, random, re
from typing import List, Dict, Optional
from pydantic import BaseModel, ValidationError

# Optional OpenAI import; app works without it
try:
    from openai import OpenAI
    _HAS_OPENAI = True
except Exception:
    _HAS_OPENAI = False

class MCQ(BaseModel):
    question: str
    options: List[str]
    answer_index: int  # 0..3
    explanation: str
    subject: str
    difficulty: str  # "easy" | "medium" | "hard"
    language: str = "en"
    hints: Optional[List[str]] = None

_DEF_BANK_PATH = os.path.join(os.path.dirname(__file__), 'local_bank.json')

def load_local_bank(path: str = _DEF_BANK_PATH) -> Dict:
    with open(path, 'r', encoding='utf-8') as f:
        return json.load(f)

def next_difficulty(prev_diff: str, score: int, total: int) -> str:
    rate = score / max(total, 1)
    ladder = ["easy", "medium", "hard"]
    i = ladder.index(prev_diff)
    if rate >= 0.8 and i < 2:
        return ladder[i+1]
    if rate < 0.4 and i > 0:
        return ladder[i-1]
    return prev_diff

SYS_PROMPT = (
    "You are an expert African educator. Create culturally relevant, clear MCQs. " 
    "Return STRICT JSON with fields: question, options (4), answer_index (0..3), explanation. " 
    "Avoid trick questions; keep language simple and respond in the requested language."
)

GEN_TEMPLATE = (
    "Create {n} MCQs for subject: {subject}. Difficulty: {difficulty}. Language: {language}. " 
    "Prefer African contexts/examples. Return ONLY a JSON list."
)

def generate_mcqs_openai(subject: str, difficulty: str, n: int = 5, language: str = 'en') -> List[MCQ]:
    if not _HAS_OPENAI:
        raise RuntimeError("OpenAI SDK not available.")
    api_key = os.getenv("OPENAI_API_KEY")
    if not api_key:
        raise RuntimeError("OPENAI_API_KEY not set.")
    client = OpenAI(api_key=api_key)
    prompt = GEN_TEMPLATE.format(subject=subject, difficulty=difficulty, n=n, language=language)
    resp = client.chat.completions.create(
        model="gpt-4o-mini",
        temperature=0.7,
        messages=[
            {"role": "system", "content": SYS_PROMPT},
            {"role": "user", "content": prompt}
        ]
    )
    raw = resp.choices[0].message.content
    m = re.search(r"\[.*\]", raw, re.DOTALL)
    data = json.loads(m.group(0) if m else raw)
    mcqs = []
    for item in data:
        try:
            mcqs.append(MCQ(
                question=str(item["question"]).strip(),
                options=[str(o) for o in item["options"]][:4],
                answer_index=int(item["answer_index"]),
                explanation=str(item["explanation"]).strip(),
                subject=subject,
                difficulty=difficulty,
                language=language,
                hints=item.get("hints")
            ))
        except (KeyError, ValidationError, ValueError):
            continue
    if not mcqs:
        raise ValueError("Failed to parse MCQs from OpenAI response.")
    return mcqs

def sample_from_bank(subject: str, difficulty: str, n: int = 5, language: str = 'en', bank: Dict = None) -> List[MCQ]:
    bank = bank or load_local_bank()
    subj = bank.get(subject, {})
    lang_block = subj.get(language) or subj.get('en', {})
    items = lang_block.get(difficulty, [])
    if not items:
        # fallback to any difficulty
        items = []
        for d in ["easy","medium","hard"]:
            items.extend(lang_block.get(d, []))
    random.shuffle(items)
    picked = items[:n]
    out = []
    for it in picked:
        out.append(MCQ(
            subject=subject,
            difficulty=difficulty,
            question=it["question"],
            options=[str(o) for o in it["options"]][:4],
            answer_index=int(it["answer_index"]),
            explanation=it.get("explanation",""),
            language=language,
            hints=it.get("hints")
        ))
    return out

def get_questions(subject: str, difficulty: str, n: int, use_offline: bool, language: str = 'en') -> List[MCQ]:
    if use_offline:
        return sample_from_bank(subject, difficulty, n, language)
    try:
        return generate_mcqs_openai(subject, difficulty, n, language)
    except Exception:
        return sample_from_bank(subject, difficulty, n, language)
