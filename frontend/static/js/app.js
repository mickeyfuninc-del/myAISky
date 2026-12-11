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

}

// 지역마다 고정된 색 (차트 선, 범례, 지역 목록에 공통 사용)
const REGION_COLOR_MAP = {
  "서울": "#E0A060",
  "인천": "#6FBF95",
  "대전": "#7FA3DD",
  "대구": "#E07A62",
  "광주": "#B494DB",
  "부산": "#58B5B5",
  "제주": "#E3D16A",
};

function regionColor(name) {
  return REGION_COLOR_MAP[name] || "#9A9A9A";
}

function svgEl(tag, attrs = {}) {
  const el = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [k, v] of Object.entries(attrs)) el.setAttribute(k, v);
  return el;
}

function renderTrend(data) {
  const box = $("trend");
  box.textContent = "";
  const points = data.points || [];
  if (points.length === 0) {
    box.innerHTML = '<div class="empty">기록을 모으는 중입니다. 지역 데이터가 갱신되면 선이 그려집니다.</div>';
    return;
  }

  const W = 640, H = 260, PL = 44, PR = 16, PT = 14, PB = 30;
  const plotW = W - PL - PR, plotH = H - PT - PB;
  const values = points.flatMap(p => Object.values(p.values)).filter(v => v != null);
  const min = Math.floor(Math.min(...values)) - 1;
  const max = Math.ceil(Math.max(...values)) + 1;
  const x = i => PL + (points.length === 1 ? plotW / 2 : (i * plotW) / (points.length - 1));
  const y = v => PT + ((max - v) * plotH) / (max - min || 1);

  const svg = svgEl("svg", { viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": "지역별 온도 선그래프" });

  // 가로 격자선 + Y축 눈금
  for (let t = 0; t <= 4; t++) {
    const v = min + ((max - min) * t) / 4;
    svg.append(svgEl("line", { x1: PL, x2: W - PR, y1: y(v), y2: y(v), stroke: "#E6DFD0", "stroke-width": 1 }));
    const label = svgEl("text", { x: PL - 8, y: y(v) + 4, "text-anchor": "end", "font-size": 11, fill: "#7A7566" });
    label.textContent = `${v.toFixed(0)}°`;
    svg.append(label);
  }

  // X축 시간 라벨 (최대 6개)
  const step = Math.ceil(points.length / 6);
  points.forEach((p, i) => {
    if (i % step !== 0 && i !== points.length - 1) return;
    const label = svgEl("text", { x: x(i), y: H - 8, "text-anchor": "middle", "font-size": 11, fill: "#7A7566" });
    label.textContent = p.time;
    svg.append(label);
  });

  // 지역별 선 + 점
  (data.regions || []).forEach((region, ri) => {
    const color = regionColor(region);
    const pts = points
      .map((p, i) => ({ i, v: p.values[region] }))
      .filter(d => d.v != null);
    if (pts.length === 0) return;
    const d = pts.map((q, k) => `${k === 0 ? "M" : "L"}${x(q.i)},${y(q.v)}`).join(" ");
    svg.append(svgEl("path", { d, fill: "none", stroke: color, "stroke-width": 2.2, "stroke-linejoin": "round" }));
    pts.forEach(q => svg.append(svgEl("circle", { cx: x(q.i), cy: y(q.v), r: 3, fill: color })));
  });

  box.append(svg);

  // 범례: 지역명 + 최신 기온
  const latest = points[points.length - 1].values;
  const legend = document.createElement("div");
  legend.className = "legend";
  (data.regions || []).forEach((region, ri) => {
    const item = document.createElement("span");
    item.className = "legend-item";
    const sw = document.createElement("span");
    sw.className = "legend-swatch";
    sw.style.background = regionColor(region);
    const v = latest[region];
    item.append(sw, document.createTextNode(`${region} ${v != null ? v + "°C" : "-"}`));
    legend.append(item);
  });
  box.append(legend);
}

async function refreshTrend() {
  try {
    renderTrend(await fetch("/api/regions-history").then(r => r.json()));
  } catch (e) {
    $("trend").textContent = "트렌드 데이터를 불러오지 못했습니다.";
  }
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
    name.style.color = regionColor(g.location);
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
  await refreshTrend();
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

$("btn-slack").addEventListener("click", async (ev) => {
  const btn = ev.currentTarget;
  btn.disabled = true;
  $("output").textContent = "Slack으로 보내는 중...";
  try {
    const res = await fetch("/api/slack-report", { method: "POST" });
    const data = await res.json();
    $("output").textContent = res.ok ? `Slack 전송 완료\n\n${data.message}` : data.detail;
    await refresh();
  } catch (e) {
    $("output").textContent = "Slack 전송 실패: " + e;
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
