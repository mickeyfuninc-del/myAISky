"""myAISky backend - FastAPI server with a SQLite weather log hub.

Run from the project root (see run.bat):
    uvicorn backend.main:app --reload
"""

import os
import sqlite3
from collections import deque
from contextlib import asynccontextmanager, contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests
from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles

BACKEND_DIR = Path(__file__).resolve().parent
PROJECT_DIR = BACKEND_DIR.parent
FRONTEND_DIR = PROJECT_DIR / "frontend"
DB_PATH = BACKEND_DIR / "weather_logs.db"
KST = timezone(timedelta(hours=9))

# 기상청 단기예보 API - 초단기실황 조회 (공공데이터포털 서비스 키 필요)
KMA_URL = "https://apis.data.go.kr/1360000/VilageFcstInfoService_2.0/getUltraSrtNcst"
KMA_SERVICE_KEY = os.getenv("KMA_SERVICE_KEY", "")
KMA_NX = int(os.getenv("KMA_NX", "55"))   # 격자 X (서울 기준: 55)
KMA_NY = int(os.getenv("KMA_NY", "127"))  # 격자 Y (서울 기준: 127)

PTY_LABELS = {
    "0": "강수 없음",
    "1": "비",
    "2": "비/눈",
    "3": "눈",
    "5": "빗방울",
    "6": "빗방울/눈날림",
    "7": "눈날림",
}

SCHEMA = """
CREATE TABLE IF NOT EXISTS weather_logs (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    temperature REAL    NOT NULL,
    condition   TEXT    NOT NULL,
    timestamp   TEXT    NOT NULL
)
"""


# ---------------------------------------------------------------- SQLite
@contextmanager
def get_db():
    """커넥션을 열고, 성공 시 커밋 / 실패 시 롤백 후 닫는다."""
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db() -> None:
    """backend/weather_logs.db 와 테이블이 없으면 자동 생성한다."""
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    with get_db() as conn:
        conn.execute(SCHEMA)


def save_weather_log(temperature: float, condition: str, timestamp: str) -> int:
    """기상 기록을 파라미터 바인딩으로 안전하게 적재하고 id를 반환한다."""
    with get_db() as conn:
        cur = conn.execute(
            "INSERT INTO weather_logs (temperature, condition, timestamp) VALUES (?, ?, ?)",
            (temperature, condition, timestamp),
        )
        return cur.lastrowid


def recent_temperatures(limit: int = 12) -> list[dict]:
    """트렌드 차트용 최근 온도 기록 (오래된 순)."""
    with get_db() as conn:
        rows = conn.execute(
            "SELECT temperature, timestamp FROM weather_logs ORDER BY id DESC LIMIT ?",
            (limit,),
        ).fetchall()
    return [{"time": r["timestamp"][11:16], "temp": r["temperature"]} for r in reversed(rows)]


# ---------------------------------------------------------------- App
@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db()
    yield


app = FastAPI(title="myAISky", version="0.2.0", lifespan=lifespan)

# 프론트엔드 정적 파일: /static/css/..., /static/js/..., /static/images/sky.jpg
app.mount("/static", StaticFiles(directory=FRONTEND_DIR / "static"), name="static")

# 메모리 상태
latest_weather: dict | None = None
latest_fetched_at: datetime | None = None
WEATHER_TTL = timedelta(minutes=10)  # 이 시간이 지나면 /api/weather 호출 시 자동 재동기화
agent_logs: deque = deque(maxlen=100)


def add_log(level: str, message: str) -> None:
    """AI 에이전트 로그 패널에 표시될 항목을 기록한다."""
    agent_logs.append({
        "time": datetime.now(KST).strftime("%H:%M:%S"),
        "level": level,
        "message": message,
    })


def fetch_kma_current(nx: int = KMA_NX, ny: int = KMA_NY) -> dict:
    """기상청 초단기실황 API에서 현재 기온과 강수 상태를 가져온다."""
    if not KMA_SERVICE_KEY:
        raise RuntimeError("KMA_SERVICE_KEY 환경변수가 설정되지 않았습니다.")

    now = datetime.now(KST)
    # 초단기실황은 매시 40분 이후에 갱신되므로, 40분 이전이면 직전 정시 값을 사용
    if now.minute < 40:
        now -= timedelta(hours=1)

    params = {
        "serviceKey": KMA_SERVICE_KEY,
        "pageNo": 1,
        "numOfRows": 10,
        "dataType": "JSON",
        "base_date": now.strftime("%Y%m%d"),
        "base_time": now.strftime("%H00"),
        "nx": nx,
        "ny": ny,
    }
    resp = requests.get(KMA_URL, params=params, timeout=5)
    resp.raise_for_status()
    body = resp.json()["response"]
    if body["header"]["resultCode"] != "00":
        raise RuntimeError(f"기상청 API 오류: {body['header']['resultMsg']}")

    items = body["body"]["items"]["item"]
    values = {item["category"]: item["obsrValue"] for item in items}
    pty_code = str(int(float(values.get("PTY", 0))))

    observed = now.replace(minute=0, second=0, microsecond=0)
    return {
        "source": "KMA",
        "location": "서울",
        "temperature": float(values["T1H"]),
        "humidity": float(values.get("REH", 0)),
        "precipitation_type": PTY_LABELS.get(pty_code, "알 수 없음"),
        "base_datetime": observed.strftime("%Y-%m-%d %H:00"),
        "timestamp": observed.isoformat(timespec="seconds"),
    }


def demo_weather() -> dict:
    """API 키가 없거나 호출이 실패했을 때 쓰는 샘플 데이터."""
    now = datetime.now(KST)
    return {
        "source": "DEMO",
        "location": "서울",
        "temperature": 18.5,
        "humidity": 55.0,
        "precipitation_type": "강수 없음",
        "base_datetime": now.strftime("%Y-%m-%d %H:00"),
    }


def refresh_weather() -> dict:
    """기상 데이터를 새로 가져와 DB에 적재하고 최신 상태를 갱신한다."""
    global latest_weather, latest_fetched_at
    try:
        data = fetch_kma_current()
        add_log("INFO", f"기상청 데이터 동기화 완료: {data['temperature']}°C")
    except Exception as exc:  # 네트워크/키 문제 시에도 대시보드는 동작하도록 함
        data = demo_weather()
        add_log("WARN", f"실데이터 조회 실패, 샘플 데이터 사용 - {exc}")

    # 샘플 데이터는 DB에 적재하지 않고, 기상청 실측값만 저장한다
    if data["source"] == "KMA":
        save_weather_log(data["temperature"], data["precipitation_type"], data["timestamp"])
    latest_weather = data
    latest_fetched_at = datetime.now(KST)
    return data


# ---------------------------------------------------------------- API
@app.get("/api/weather")
def get_weather() -> dict:
    """현재 기상 데이터 + 최근 온도 히스토리 (최초 호출 시 자동 동기화)."""
    stale = latest_fetched_at is None or datetime.now(KST) - latest_fetched_at > WEATHER_TTL
    data = refresh_weather() if latest_weather is None or stale else latest_weather
    return {**data, "history": recent_temperatures()}


@app.post("/api/sync")
def sync_weather() -> dict:
    """수동 제어: 기상 데이터를 다시 동기화하고 DB에 적재한다."""
    return {"status": "ok", "weather": refresh_weather()}


@app.get("/api/weather/logs")
def list_weather_logs(
    limit: int = Query(20, ge=1, le=200),
    offset: int = Query(0, ge=0),
) -> list[dict]:
    """SQLite에 적재된 기상 기록을 최신순으로 조회한다."""
    with get_db() as conn:
        rows = conn.execute(
            "SELECT id, temperature, condition, timestamp FROM weather_logs "
            "ORDER BY id DESC LIMIT ? OFFSET ?",
            (limit, offset),
        ).fetchall()
    return [dict(r) for r in rows]


@app.get("/api/weather/logs/{log_id}")
def get_weather_log(log_id: int) -> dict:
    """기상 기록 한 건을 id로 조회한다."""
    with get_db() as conn:
        row = conn.execute(
            "SELECT id, temperature, condition, timestamp FROM weather_logs WHERE id = ?",
            (log_id,),
        ).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="해당 기록이 없습니다.")
    return dict(row)


@app.post("/api/report")
def generate_report() -> dict:
    """수동 제어: 최신 데이터를 바탕으로 간단한 리포트 텍스트를 생성한다."""
    if latest_weather is None:
        raise HTTPException(status_code=409, detail="먼저 데이터 동기화를 실행하세요.")

    temp = latest_weather["temperature"]
    if temp >= 28:
        feel = "매우 더운 날씨입니다. 수분 섭취에 유의하세요."
    elif temp <= 0:
        feel = "영하의 추운 날씨입니다. 보온에 신경 쓰세요."
    else:
        feel = "비교적 쾌적한 날씨입니다."

    report = (
        f"[myAISky 리포트] {latest_weather['location']} · {latest_weather['base_datetime']}\n"
        f"- 현재 기온: {temp}°C\n"
        f"- 습도: {latest_weather['humidity']}%\n"
        f"- 강수 상태: {latest_weather['precipitation_type']}\n"
        f"- 데이터 출처: {latest_weather['source']}\n"
        f"- 분석: {feel}"
    )
    add_log("INFO", "리포트 생성 완료")
    return {"report": report}


@app.get("/api/logs")
def get_logs() -> list:
    """AI 에이전트 실시간 로그 (최신순)."""
    return list(reversed(agent_logs))


# Open-Meteo 글로벌 기상 (API 키 불필요)
OPEN_METEO_URL = "https://api.open-meteo.com/v1/forecast"
GLOBAL_CITIES = [
    ("서울", 37.5665, 126.9780),
    ("도쿄", 35.6762, 139.6503),
    ("베이징", 39.9042, 116.4074),
    ("런던", 51.5074, -0.1278),
    ("파리", 48.8566, 2.3522),
    ("뉴욕", 40.7128, -74.0060),
    ("시드니", -33.8688, 151.2093),
]
# WMO 날씨 코드 → 한글 라벨
WMO_LABELS = {
    0: "맑음", 1: "대체로 맑음", 2: "구름 조금", 3: "흐림",
    45: "안개", 48: "짙은 안개",
    51: "약한 이슬비", 53: "이슬비", 55: "강한 이슬비",
    61: "약한 비", 63: "비", 65: "강한 비",
    71: "약한 눈", 73: "눈", 75: "강한 눈", 77: "싸락눈",
    80: "소나기", 81: "강한 소나기", 82: "매우 강한 소나기",
    85: "약한 눈 소나기", 86: "강한 눈 소나기",
    95: "뇌우", 96: "우박 동반 뇌우", 99: "강한 우박 뇌우",
}


def fetch_open_meteo() -> list[dict]:
    """Open-Meteo에서 주요 도시의 현재 기온, 습도, 날씨 상태를 한 번에 가져온다."""
    params = {
        "latitude": ",".join(str(lat) for _, lat, _ in GLOBAL_CITIES),
        "longitude": ",".join(str(lon) for _, _, lon in GLOBAL_CITIES),
        "current": "temperature_2m,relative_humidity_2m,weather_code",
        "timezone": "auto",
    }
    resp = requests.get(OPEN_METEO_URL, params=params, timeout=8)
    resp.raise_for_status()

    results = []
    for (city, _, _), item in zip(GLOBAL_CITIES, resp.json()):
        cur = item["current"]
        results.append({
            "city": city,
            "temperature": cur["temperature_2m"],
            "humidity": cur["relative_humidity_2m"],
            "condition": WMO_LABELS.get(cur["weather_code"], "알 수 없음"),
            "time": cur["time"][11:16],
        })
    return results


@app.get("/api/global-weather")
def get_global_weather() -> list[dict]:
    """Open-Meteo 글로벌 도시 현재 날씨 목록."""
    try:
        return fetch_open_meteo()
    except Exception as exc:
        add_log("WARN", f"Open-Meteo 조회 실패 - {exc}")
        raise HTTPException(status_code=502, detail="Open-Meteo 데이터를 가져오지 못했습니다.")


# ---------------------------------------------------------------- UI
@app.get("/", response_class=HTMLResponse)
def dashboard() -> str:
    """frontend/index.html 템플릿을 렌더링해 반환한다."""
    return (FRONTEND_DIR / "index.html").read_text(encoding="utf-8")
