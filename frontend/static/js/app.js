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
  $("source").textContent = w.source === "KMA" ? "기상청 실측" : "샘플 데이터";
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

function renderGlobal(list) {
  const box = $("global");
  box.textContent = "";
  list.forEach(g => {
    const row = document.createElement("div");
    row.className = "global-row";
    const city = document.createElement("span");
    city.className = "global-city";
    city.textContent = g.city;
    const cond = document.createElement("span");
    cond.className = "global-cond";
    cond.textContent = `${conditionIcon(g.condition)} ${g.condition} · 습도 ${g.humidity}%`;
    const temp = document.createElement("span");
    temp.className = "global-temp";
    temp.textContent = `${g.temperature}°C`;
    row.append(city, cond, temp);
    box.append(row);
  });
}

async function refreshGlobal() {
  try {
    const res = await fetch("/api/global-weather");
    if (!res.ok) throw new Error(res.status);
    renderGlobal(await res.json());
  } catch (e) {
    $("global").textContent = "Open-Meteo 데이터를 불러오지 못했습니다.";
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
  refreshGlobal();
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
