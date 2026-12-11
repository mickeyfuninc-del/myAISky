const $ = (id) => document.getElementById(id);

function conditionIcon(c) {
  if (c.includes("눈")) return "❄️";
  if (c.includes("뇌우")) return "⛈️";
  if (c.includes("비") || c.includes("빗방울") || c.includes("소나기")) return "🌧️";
  if (c.includes("흐림") || c.includes("구름")) return "☁️";
  if (c.includes("안개")) return "🌫️";
  if (c.includes("맑음") || c === "강수 없음") return "☀️";
  return "🌡️";
}

function renderWeather(w) {
  $("temp").textContent = `${w.temperature}°C`;
  $("humidity").textContent = `${w.humidity}%`;
  $("precip").textContent = `${conditionIcon(w.precipitation_type)} ${w.precipitation_type}`;
  $("source").textContent = w.source === "KMA" ? "Korea Meteorological Administration (KMA)" : "샘플 데이터";
  $("analysis").textContent =
    `${w.location} · ${w.base_datetime} 기준, 기온 ${w.temperature}°C, 습도 ${w.humidity}%` +
    ` (${w.precipitation_type}). 출처: ${w.source === "KMA" ? "Korea Meteorological Administration (KMA)" : "샘플"}`;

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

function renderRegions(list) {
  const box = $("regions");
  box.textContent = "";
  list.forEach(g => {
    const row = document.createElement("div");
    row.className = "region-row";
    const name = document.createElement("span");
    name.className = "region-name";
    name.textContent = g.location;
    const cond = document.createElement("span");
    cond.className = "region-cond";
    cond.textContent = `${conditionIcon(g.precipitation_type)} ${g.precipitation_type} · 습도 ${g.humidity}%`;
    const temp = document.createElement("span");
    temp.className = "region-temp";
    temp.textContent = `${g.temperature}°C`;
    row.append(name, cond, temp);
    box.append(row);
  });
}

async function refreshRegions() {
  try {
    const res = await fetch("/api/regions-weather");
    if (!res.ok) throw new Error(res.status);
    renderRegions(await res.json());
  } catch (e) {
    $("regions").textContent = "KMA 지역 데이터를 불러오지 못했습니다.";
  }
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
  refreshRegions();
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

function renderAutoSync(state) {
  const btn = $("btn-auto");
  btn.textContent = `10분 자동 동기화: ${state.enabled ? "ON" : "OFF"}`;
  btn.classList.toggle("is-on", state.enabled);
  btn.setAttribute("aria-pressed", String(state.enabled));
}

async function loadAutoSync() {
  try {
    renderAutoSync(await fetch("/api/auto-sync").then(r => r.json()));
  } catch (e) {
    $("btn-auto").textContent = "자동 동기화 상태를 불러오지 못했습니다";
  }
}

$("btn-auto").addEventListener("click", async (ev) => {
  const btn = ev.currentTarget;
  const next = btn.getAttribute("aria-pressed") !== "true";
  btn.disabled = true;
  try {
    const res = await fetch("/api/auto-sync", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ enabled: next }),
    });
    const state = await res.json();
    renderAutoSync(state);
    $("output").textContent = state.enabled
      ? "자동 동기화를 켰습니다. 10분마다 기상청 데이터를 가져옵니다."
      : "자동 동기화를 껐습니다.";
  } catch (e) {
    $("output").textContent = "자동 동기화 설정 실패: " + e;
  } finally {
    btn.disabled = false;
  }
});

refresh();
loadAutoSync();
setInterval(refresh, 60000);
