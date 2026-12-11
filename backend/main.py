"""myAISky backend - FastAPI server with a SQLite weather log hub.

Run from the project root (see run.bat):
    uvicorn backend.main:app --reload
"""

import asyncio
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
from pydantic import BaseModel

BACKEND_DIR = Path(__file__).resolve().parent
PROJECT_DIR = BACKEND_DIR.parent
FRONTEND_DIR = PROJECT_DIR / "frontend"
DB_PATH = BACKEND_DIR / "weather_logs.db"
KST = timezone(timedelta(hours=9))


def load_env_file(path: Path, names: tuple[str, ...]) -> None:
    """.env에서 이 앱이 쓰는 값만 읽는다. 이미 설정된 환경변수가 우선한다."""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        name, sep, value = line.partition("=")
        name = name.strip()
        if sep and name in names:
            os.environ.setdefault(name, value.strip().strip("'\""))


load_env_file(PROJECT_DIR / ".env", ("KMA_SERVICE_KEY", "KMA_NX", "KMA_NY", "SLACK_WEBHOOK_URL"))

# 기상청 단기예보 API - 초단기실황 조회 (공공데이터포털 서비스 키 필요)
KMA_URL = "https://apis.data.go.kr/1360000/VilageFcstInfoService_2.0/getUltraSrtNcst"
KMA_SERVICE_KEY = os.getenv("KMA_SERVICE_KEY", "")
KMA_NX = int(os.getenv("KMA_NX", "55"))   # 격자 X (서울 기준: 55)
KMA_NY = int(os.getenv("KMA_NY", "127"))  # 격자 Y (서울 기준: 127)
# Slack Incoming Webhook 주소 (https://hooks.slack.com/services/...)
SLACK_WEBHOOK_URL = os.getenv("SLACK_WEBHOOK_URL", "")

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
    auto_task = asyncio.create_task(auto_sync_loop())
    yield
    auto_task.cancel()


app = FastAPI(title="myAISky", version="0.2.0", lifespan=lifespan)

# 프론트엔드 정적 파일: /static/css/..., /static/js/..., /static/images/sky.jpg
app.mount("/static", StaticFiles(directory=FRONTEND_DIR / "static"), name="static")

# 메모리 상태
latest_weather: dict | None = None
latest_fetched_at: datetime | None = None
WEATHER_TTL = timedelta(minutes=10)  # 이 시간이 지나면 /api/weather 호출 시 자동 재동기화
agent_logs: deque = deque(maxlen=100)


def _redact(text: str) -> str:
    """로그에 서비스 키가 노출되지 않도록 원문/URL 인코딩 형태를 모두 가린다."""
    from urllib.parse import quote
    if KMA_SERVICE_KEY:
        for secret in {KMA_SERVICE_KEY, quote(KMA_SERVICE_KEY, safe="")}:
            text = text.replace(secret, "***")
    if SLACK_WEBHOOK_URL:
        text = text.replace(SLACK_WEBHOOK_URL, "***")
    return text


def add_log(level: str, message: str) -> None:
    """AI 에이전트 로그 패널에 표시될 항목을 기록한다."""
    agent_logs.append({
        "time": datetime.now(KST).strftime("%H:%M:%S"),
        "level": level,
        "message": _redact(message),
    })


def fetch_kma_current(nx: int = KMA_NX, ny: int = KMA_NY, location: str = "서울") -> dict:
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
    try:
        resp = requests.get(KMA_URL, params=params, timeout=5)
    except requests.RequestException as exc:
        # requests 예외 메시지에는 URL(서비스 키 포함)이 들어가므로 종류만 남긴다
        raise RuntimeError(f"기상청 API 연결 실패: {type(exc).__name__}") from None
    if resp.status_code != 200:
        # 403(키 거부/미승인), 401, 429, 5xx 등 상태 코드만 보고한다
        raise RuntimeError(f"기상청 API HTTP {resp.status_code}")
    try:
        body = resp.json()["response"]
    except (ValueError, KeyError) as exc:
        raise RuntimeError(f"기상청 API 응답 형식 오류: {type(exc).__name__}") from None
    if body["header"]["resultCode"] != "00":
        raise RuntimeError(f"기상청 API 오류: {body['header']['resultMsg']}")

    items = body["body"]["items"]["item"]
    values = {item["category"]: item["obsrValue"] for item in items}
    pty_code = str(int(float(values.get("PTY", 0))))

    observed = now.replace(minute=0, second=0, microsecond=0)
    return {
        "source": "KMA",
        "location": location,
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


last_good_weather: dict | None = None  # 마지막 KMA 실측 성공값 (장애/키 거부 시 폴백용)


def refresh_weather() -> dict:
    """기상 데이터를 새로 가져와 DB에 적재하고 최신 상태를 갱신한다."""
    global latest_weather, latest_fetched_at, last_good_weather
    try:
        data = fetch_kma_current()
        last_good_weather = data
        add_log("INFO", f"Korea Meteorological Administration (KMA) 동기화 완료: {data['temperature']}°C")
    except Exception as exc:  # 네트워크/키 문제 시에도 대시보드는 동작하도록 함
        if last_good_weather is not None:
            # 마지막 성공 캐시 사용 (cached=True: 새 관측값이 아니므로 DB에 다시 적재하지 않음)
            data = {**last_good_weather, "cached": True}
            add_log("WARN", f"실데이터 조회 실패, 마지막 성공 캐시 사용 - {exc}")
        else:
            data = demo_weather()
            add_log("WARN", f"실데이터 조회 실패, 샘플 데이터 사용 - {exc}")

    # 샘플 데이터·캐시 데이터는 DB에 적재하지 않고, 새로 받은 KMA 실측값만 저장한다
    if data["source"] == "KMA" and not data.get("cached"):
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


# ---------------------------------------------------------------- 자동 동기화
AUTO_SYNC_INTERVAL_SECONDS = 600  # 10분
auto_sync_enabled = False


class AutoSyncToggle(BaseModel):
    enabled: bool


async def auto_sync_loop() -> None:
    """켜져 있을 때 10분마다 기상 데이터를 동기화한다 (서버 백그라운드 작업)."""
    while True:
        await asyncio.sleep(AUTO_SYNC_INTERVAL_SECONDS)
        if auto_sync_enabled:
            await asyncio.to_thread(refresh_weather)
            add_log("INFO", "자동 동기화 실행 (10분 주기)")


@app.get("/api/auto-sync")
def get_auto_sync() -> dict:
    """자동 동기화 상태 조회."""
    return {"enabled": auto_sync_enabled, "interval_minutes": AUTO_SYNC_INTERVAL_SECONDS // 60}


@app.post("/api/auto-sync")
def set_auto_sync(body: AutoSyncToggle) -> dict:
    """자동 동기화 on/off 전환."""
    global auto_sync_enabled
    auto_sync_enabled = body.enabled
    add_log("INFO", f"자동 동기화 {'ON' if auto_sync_enabled else 'OFF'} (10분 주기)")
    return {"enabled": auto_sync_enabled, "interval_minutes": AUTO_SYNC_INTERVAL_SECONDS // 60}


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


def build_slack_message() -> str:
    """서울 리포트에 주요 지역 현황을 덧붙인 Slack 메시지를 만든다."""
    get_weather()  # 데이터가 없거나 오래됐으면 새로 동기화
    lines = [generate_report()["report"]]
    try:
        regions = fetch_regions_weather()
    except Exception as exc:
        add_log("WARN", f"Slack 리포트에서 지역 현황 제외 - {exc}")
    else:
        lines.append("\n[주요 지역]")
        lines += [
            f"• {r['location']}: {r['temperature']}°C · 습도 {r['humidity']}% · {r['precipitation_type']}"
            for r in regions
        ]
    return "\n".join(lines)


@app.post("/api/slack-report")
def send_slack_report() -> dict:
    """수동 제어: 날씨 리포트를 Slack 채널로 전송한다."""
    if not SLACK_WEBHOOK_URL:
        raise HTTPException(status_code=503, detail=".env에 SLACK_WEBHOOK_URL을 설정한 뒤 서버를 다시 시작하세요.")
    message = build_slack_message()
    try:
        resp = requests.post(SLACK_WEBHOOK_URL, json={"text": message}, timeout=5)
    except requests.RequestException as exc:
        # 예외 메시지에는 Webhook 주소가 들어가므로 종류만 남긴다
        error = f"연결 실패: {type(exc).__name__}"
    else:
        error = None if resp.status_code == 200 else f"HTTP {resp.status_code} {resp.text[:80]}"
    if error:
        add_log("WARN", f"Slack 전송 실패 - {error}")
        raise HTTPException(status_code=502, detail=f"Slack 전송 실패 ({error})")
    add_log("INFO", "Slack 날씨 리포트 전송 완료")
    return {"status": "ok", "message": message}


@app.get("/api/logs")
def get_logs() -> list:
    """AI 에이전트 실시간 로그 (최신순)."""
    return list(reversed(agent_logs))


# KMA 초단기실황 주요 지역 격자 (국내 지역만 제공)
KMA_REGIONS = [
    ("서울", 55, 127),
    ("인천", 55, 124),
    ("대전", 67, 100),
    ("대구", 89, 90),
    ("광주", 58, 74),
    ("부산", 98, 76),
    ("제주", 52, 38),
]
REGIONS_TTL = timedelta(minutes=10)
regions_cache: list[dict] | None = None
regions_fetched_at: datetime | None = None
regions_history: deque = deque(maxlen=48)  # 지역별 온도 기록 (선그래프용, 재시작 시 초기화)


def fetch_regions_weather() -> list[dict]:
    """KMA 초단기실황으로 주요 지역의 현재 기온과 상태를 가져온다. 10분간 캐시한다."""
    global regions_cache, regions_fetched_at
    now = datetime.now(KST)
    if regions_cache is not None and now - regions_fetched_at <= REGIONS_TTL:
        return regions_cache

    results = []
    for name, nx, ny in KMA_REGIONS:
        try:
            results.append(fetch_kma_current(nx, ny, location=name))
        except Exception as exc:
            add_log("WARN", f"KMA {name} 조회 실패 - {exc}")
    if not results:
        if regions_cache is not None:
            # 전부 실패 시 마지막 성공 캐시를 쓰고, 10분 동안은 재호출하지 않아 KMA 호출 폭주를 막는다
            add_log("WARN", "KMA 지역 조회 전부 실패, 마지막 성공 캐시 사용")
            regions_fetched_at = now
            return regions_cache
        raise RuntimeError("모든 지역 조회에 실패했습니다.")

    regions_cache = results
    regions_fetched_at = now
    regions_history.append({
        "time": now.strftime("%H:%M"),
        "values": {r["location"]: r["temperature"] for r in results},
    })
    return results


@app.get("/api/regions-weather")
def get_regions_weather() -> list[dict]:
    """KMA 주요 지역 현재 날씨 목록."""
    try:
        return fetch_regions_weather()
    except Exception as exc:
        add_log("WARN", f"KMA 지역 날씨 조회 실패 - {exc}")
        raise HTTPException(status_code=502, detail="KMA 지역 데이터를 가져오지 못했습니다.")


@app.get("/api/regions-history")
def get_regions_history() -> dict:
    """지역별 온도 기록 (시간순). 선그래프에 사용한다."""
    return {"regions": [name for name, _, _ in KMA_REGIONS], "points": list(regions_history)}


# ---------------------------------------------------------------- UI
@app.get("/", response_class=HTMLResponse)
def dashboard() -> str:
    """frontend/index.html 템플릿을 렌더링해 반환한다."""
    return (FRONTEND_DIR / "index.html").read_text(encoding="utf-8")
