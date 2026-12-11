"""myAISky - AI Weather & Agent Monitoring Dashboard (FastAPI mini backend).

실행 방법
    python app.py                       # 안내 출력 후 서버 실행
    uvicorn app:app --reload --port 8000  # 직접 uvicorn으로 실행
"""

import os
from collections import deque
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests
from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles

BASE_DIR = Path(__file__).resolve().parent
KST = timezone(timedelta(hours=9))

# 기상청 단기예보 API - 초단기실황 조회 (공공데이터포털 서비스 키 필요)
KMA_URL = "https://apis.data.go.kr/1360000/VilageFcstInfoService_2.0/getUltraSrtNcst"
KMA_SERVICE_KEY = os.getenv("KMA_SERVICE_KEY", "")
KMA_NX = int(os.getenv("KMA_NX", "60"))   # 격자 X (기본: 서울)
KMA_NY = int(os.getenv("KMA_NY", "127"))  # 격자 Y (기본: 서울)

PTY_LABELS = {
    "0": "강수 없음",
    "1": "비",
    "2": "비/눈",
    "3": "눈",
    "5": "빗방울",
    "6": "빗방울/눈날림",
    "7": "눈날림",
}

app = FastAPI(title="myAISky", version="0.1.0")

# 배경 이미지 등 정적 파일: /images/sky.jpg 로 접근
app.mount("/images", StaticFiles(directory=BASE_DIR / "images"), name="images")

# 메모리 상태 (1교시 미니 백엔드 - DB 없이 유지)
latest_weather: dict | None = None
weather_history: deque = deque(maxlen=12)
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

    return {
        "source": "KMA",
        "location": "서울",
        "temperature": float(values["T1H"]),
        "humidity": float(values.get("REH", 0)),
        "precipitation_type": PTY_LABELS.get(pty_code, "알 수 없음"),
        "base_datetime": now.strftime("%Y-%m-%d %H:00"),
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
    """기상 데이터를 새로 가져와 상태와 히스토리를 갱신한다."""
    global latest_weather
    try:
        data = fetch_kma_current()
        add_log("INFO", f"기상청 데이터 동기화 완료: {data['temperature']}°C")
    except Exception as exc:  # 네트워크/키 문제 시에도 대시보드는 동작하도록 함
        data = demo_weather()
        add_log("WARN", f"실데이터 조회 실패, 샘플 데이터 사용 - {exc}")

    latest_weather = data
    weather_history.append({
        "time": datetime.now(KST).strftime("%H:%M"),
        "temp": data["temperature"],
    })
    return data


# ---------------------------------------------------------------- API
@app.get("/api/weather")
def get_weather() -> dict:
    """현재 기상 데이터를 JSON으로 반환한다 (최초 호출 시 자동 동기화)."""
    data = latest_weather or refresh_weather()
    return {**data, "history": list(weather_history)}


@app.post("/api/sync")
def sync_weather() -> dict:
    """수동 제어: 기상 데이터를 다시 동기화한다."""
    return {"status": "ok", "weather": refresh_weather()}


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


# ---------------------------------------------------------------- UI
HTML_PAGE = """<!doctype html>
<html lang="ko">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>myAISky Dashboard</title>
<style>
  :root {
    --cream: #F8F5EE;
    --ink: #2B2A27;
    --muted: #7A7566;
    --accent: #C98B4A;
    --ok: #4E8B6A;
    --charcoal: #1F2124;
    --line: #E6DFD0;
  }
  * { box-sizing: border-box; }
  html, body { margin: 0; min-height: 100%; }
  body {
    font-family: "Pretendard", "Malgun Gothic", "Segoe UI", sans-serif;
    color: var(--ink);
    background-color: #5d6b7a;
    background-image: url("/images/sky.jpg");
    background-size: cover;
    background-position: center;
    background-attachment: fixed;
    padding: 32px 16px;
  }
  .container {
    max-width: 1180px;
    margin: 0 auto;
    background: rgba(248, 245, 238, 0.94);
    border-radius: 24px;
    box-shadow: 0 18px 50px rgba(0, 0, 0, 0.25);
    padding: 28px;
  }
  header {
    display: flex; justify-content: space-between; align-items: center;
    flex-wrap: wrap; gap: 12px; margin-bottom: 24px;
  }
  h1 { margin: 0; font-size: 30px; letter-spacing: -0.5px; }
  .subtitle { margin: 4px 0 0; color: var(--muted); font-size: 14px; }
  .badge {
    display: inline-flex; align-items: center; gap: 8px;
    background: #FFFFFF; border: 1px solid var(--line);
    padding: 8px 14px; border-radius: 999px; font-size: 13px; font-weight: 600;
  }
  .dot { width: 9px; height: 9px; border-radius: 50%; background: var(--ok);
         box-shadow: 0 0 0 4px rgba(78, 139, 106, 0.2); }

  .stats { display: grid; grid-template-columns: repeat(4, 1fr); gap: 16px; margin-bottom: 20px; }
  .card {
    background: #FFFFFF; border-radius: 18px; padding: 18px 20px;
    box-shadow: 0 6px 18px rgba(60, 50, 30, 0.08);
  }
  .stat-label { font-size: 13px; color: var(--muted); }
  .stat-value { font-size: 26px; font-weight: 700; margin-top: 6px; }

  .main { display: grid; grid-template-columns: 1.4fr 1fr; gap: 20px; margin-bottom: 20px; }
  .card h2 { font-size: 16px; margin: 0 0 14px; }
  .analysis { color: var(--muted); font-size: 14px; line-height: 1.6; margin: 0 0 16px; }
  .trend { display: flex; align-items: flex-end; gap: 8px; height: 160px; padding-top: 8px; }
  .bar-wrap { flex: 1; display: flex; flex-direction: column; align-items: center; height: 100%; justify-content: flex-end; }
  .bar {
    width: 100%; border-radius: 8px 8px 4px 4px;
    background: linear-gradient(180deg, var(--accent), #E9C29A);
    min-height: 6px; transition: height .4s ease;
  }
  .bar-label { font-size: 11px; color: var(--muted); margin-top: 6px; }
  .bar-value { font-size: 11px; font-weight: 600; margin-bottom: 4px; }

  .agent {
    background: var(--charcoal); color: #E8E4DA; border-radius: 18px;
    padding: 18px 20px; box-shadow: 0 6px 18px rgba(0, 0, 0, 0.25);
    display: flex; flex-direction: column;
  }
  .agent h2 { color: #FFFFFF; }
  .log-list {
    flex: 1; overflow-y: auto; max-height: 300px; font-family: Consolas, monospace;
    font-size: 12.5px; line-height: 1.7;
  }
  .log-row { border-bottom: 1px dashed #353941; padding: 4px 0; }
  .lvl-INFO { color: #8FD3B0; }
  .lvl-WARN { color: #F2C46D; }
  .lvl-ERROR { color: #F28B82; }
  .log-time { color: #8A8F99; margin-right: 8px; }

  .control { }
  .control-row { display: flex; gap: 12px; flex-wrap: wrap; }
  button {
    border: none; cursor: pointer; font-size: 14px; font-weight: 600;
    padding: 12px 20px; border-radius: 12px; transition: transform .1s, opacity .2s;
  }
  button:hover { transform: translateY(-1px); }
  button:disabled { opacity: .5; cursor: default; transform: none; }
  .btn-primary { background: var(--ink); color: var(--cream); }
  .btn-ghost { background: transparent; color: var(--ink); border: 1px solid var(--ink); }
  pre {
    background: #F3EEE3; border-radius: 12px; padding: 14px; margin: 14px 0 0;
    white-space: pre-wrap; font-size: 13px; line-height: 1.6; min-height: 40px;
    font-family: inherit; color: var(--ink);
  }
  footer { text-align: center; color: var(--muted); font-size: 12px; margin-top: 18px; }

  @media (max-width: 900px) {
    .stats { grid-template-columns: repeat(2, 1fr); }
    .main { grid-template-columns: 1fr; }
  }
  @media (max-width: 480px) {
    body { padding: 16px; }
    .container { padding: 18px; }
    h1 { font-size: 24px; }
    .stat-value { font-size: 22px; }
  }
</style>
</head>
<body>
<div class="container">
  <header>
    <div>
      <h1>myAISky</h1>
      <p class="subtitle">AI Weather &amp; Agent Monitoring Dashboard</p>
    </div>
    <div class="badge"><span class="dot"></span>24/7 Sandbox Active</div>
  </header>

  <section class="stats">
    <div class="card"><div class="stat-label">현재 기온</div><div class="stat-value" id="temp">--°C</div></div>
    <div class="card"><div class="stat-label">습도</div><div class="stat-value" id="humidity">--%</div></div>
    <div class="card"><div class="stat-label">강수 상태</div><div class="stat-value" id="precip">--</div></div>
    <div class="card"><div class="stat-label">데이터 출처</div><div class="stat-value" id="source">--</div></div>
  </section>

  <section class="main">
    <div class="card">
      <h2>실시간 기상 데이터 분석 · 온도 트렌드</h2>
      <p class="analysis" id="analysis">데이터를 불러오는 중입니다...</p>
      <div class="trend" id="trend"></div>
    </div>

    <div class="agent">
      <h2>AI 에이전트 실시간 로그</h2>
      <div class="log-list" id="logs"></div>
    </div>
  </section>

  <section class="card control">
    <h2>Manual Control Panel</h2>
    <div class="control-row">
      <button class="btn-primary" id="btn-sync">데이터 동기화</button>
      <button class="btn-ghost" id="btn-report">리포트 생성</button>
    </div>
    <pre id="output">동기화 또는 리포트 생성 버튼을 눌러 주세요.</pre>
  </section>

  <footer>myAISky · FastAPI mini backend</footer>
</div>

<script>
  const $ = (id) => document.getElementById(id);

  function renderWeather(w) {
    $("temp").textContent = `${w.temperature}°C`;
    $("humidity").textContent = `${w.humidity}%`;
    $("precip").textContent = w.precipitation_type;
    $("source").textContent = w.source === "KMA" ? "기상청" : "샘플";
    $("analysis").textContent =
      `${w.location} · ${w.base_datetime} 기준, 기온 ${w.temperature}°C, 습도 ${w.humidity}%` +
      ` (${w.precipitation_type}).`;

    const hist = w.history || [];
    const temps = hist.map(h => h.temp);
    const min = Math.min(...temps), max = Math.max(...temps);
    const span = max - min || 1;
    const trend = $("trend");
    trend.textContent = "";
    hist.forEach(h => {
      const wrap = document.createElement("div");
      wrap.className = "bar-wrap";
      const val = document.createElement("div");
      val.className = "bar-value";
      val.textContent = h.temp;
      const bar = document.createElement("div");
      bar.className = "bar";
      bar.style.height = `${30 + ((h.temp - min) / span) * 110}px`;
      const label = document.createElement("div");
      label.className = "bar-label";
      label.textContent = h.time;
      wrap.append(val, bar, label);
      trend.append(wrap);
    });
  }

  function renderLogs(logs) {
    const box = $("logs");
    box.textContent = "";
    logs.forEach(l => {
      const row = document.createElement("div");
      row.className = "log-row";
      const t = document.createElement("span");
      t.className = "log-time";
      t.textContent = l.time;
      const lv = document.createElement("span");
      lv.className = `lvl-${l.level}`;
      lv.textContent = `[${l.level}] `;
      row.append(t, lv, document.createTextNode(l.message));
      box.append(row);
    });
  }

  async function refresh() {
    try {
      const [w, logs] = await Promise.all([
        fetch("/api/weather").then(r => r.json()),
        fetch("/api/logs").then(r => r.json()),
      ]);
      renderWeather(w);
      renderLogs(logs);
    } catch (e) {
      $("analysis").textContent = "서버 연결에 실패했습니다.";
    }
  }

  $("btn-sync").addEventListener("click", async (ev) => {
    const btn = ev.currentTarget;
    btn.disabled = true;
    $("output").textContent = "동기화 중...";
    try {
      const res = await fetch("/api/sync", { method: "POST" });
      const data = await res.json();
      $("output").textContent = `동기화 완료: ${data.weather.temperature}°C (${data.weather.source})`;
      await refresh();
    } catch (e) {
      $("output").textContent = "동기화 실패: " + e;
    } finally {
      btn.disabled = false;
    }
  });

  $("btn-report").addEventListener("click", async (ev) => {
    const btn = ev.currentTarget;
    btn.disabled = true;
    try {
      const res = await fetch("/api/report", { method: "POST" });
      const data = await res.json();
      $("output").textContent = res.ok ? data.report : data.detail;
      await refresh();
    } catch (e) {
      $("output").textContent = "리포트 생성 실패: " + e;
    } finally {
      btn.disabled = false;
    }
  });

  refresh();
  setInterval(refresh, 60000);
</script>
</body>
</html>
"""


@app.get("/", response_class=HTMLResponse)
def dashboard() -> str:
    return HTML_PAGE


if __name__ == "__main__":
    import uvicorn

    print("=" * 60)
    print(" myAISky 서버 실행 안내")
    print("=" * 60)
    print(" 1) 가상환경 생성 및 활성화 (Windows PowerShell)")
    print("      py -m venv .venv")
    print("      .\\.venv\\Scripts\\Activate.ps1")
    print(" 2) 패키지 설치")
    print("      pip install -r requirements.txt")
    print(" 3) 기상청 API 키 설정 (선택 - 없으면 샘플 데이터 사용)")
    print('      $env:KMA_SERVICE_KEY="발급받은_서비스키"')
    print(" 4) 서버 실행")
    print("      uvicorn app:app --reload --host 0.0.0.0 --port 8000")
    print(" 5) 브라우저 접속: http://127.0.0.1:8000")
    print("=" * 60)
    uvicorn.run("app:app", host="0.0.0.0", port=8000, reload=False)
