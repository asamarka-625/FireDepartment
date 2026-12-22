/* Единый клиентский движок для 5 экранов отчётов без внешних библиотек */

(function () {
  "use strict";

  function esc(s) {
    return String(s == null ? "" : s)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function formatHours(val) {
    const num = Number(val) || 0;
    const rounded = Math.round(num * 10) / 10;
    if (Number.isInteger(rounded)) return `${rounded} ч`;
    return `${String(rounded).replace(".", ",")} ч`;
  }

  function isoShift(iso, deltaDays) {
    const [y, m, d] = iso.split("-").map(Number);
    const dt = new Date(Date.UTC(y, m - 1, d + deltaDays));
    const pad = (n) => String(n).padStart(2, "0");
    return `${dt.getUTCFullYear()}-${pad(dt.getUTCMonth() + 1)}-${pad(dt.getUTCDate())}`;
  }

  function presetRange(anchorIso, preset) {
    if (preset === "month") return [isoShift(anchorIso, -29), anchorIso];
    if (preset === "quarter") return [isoShift(anchorIso, -89), anchorIso];
    if (preset === "half") return [isoShift(anchorIso, -179), anchorIso];
    if (preset === "year") return [`${anchorIso.slice(0, 4)}-01-01`, anchorIso];
    return [isoShift(anchorIso, -29), anchorIso];
  }

  function readJson(id) {
    const el = document.getElementById(id);
    if (!el) return null;
    try {
      return JSON.parse(el.textContent || "null");
    } catch {
      return null;
    }
  }

  async function fetchJson(url) {
    const resp = await fetch(url, { headers: { Accept: "application/json" } });
    if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
    return resp.json();
  }

  /* ========================================================================
     1. ОПЕРАТИВНЫЙ ДАШБОРД
     ======================================================================== */
  function initDashboard() {
    const root = document.getElementById("dash-app");
    if (!root) return;
    let data = readJson("dash-init-data");
    if (!data) return;

    const dateInp = document.getElementById("dash-date");
    const psoSel = document.getElementById("dash-pso");
    const fpsSeg = document.getElementById("dash-fps-seg");
    const fsBtn = document.getElementById("dash-fullscreen-btn");
    const expandedPsos = new Set();
    let fpsDays = data.meta.fps_days || 7;

    if (fsBtn) {
      const syncFsUi = () => {
        const isFs = Boolean(document.fullscreenElement) || document.body.classList.contains("dash-fullscreen");
        fsBtn.textContent = isFs ? "Свернуть" : "На весь экран";
      };
      fsBtn.addEventListener("click", async () => {
        const isNativeFs = Boolean(document.fullscreenElement);
        const isCssFs = document.body.classList.contains("dash-fullscreen");
        if (isNativeFs) {
          try { await document.exitFullscreen(); } catch {}
          document.body.classList.remove("dash-fullscreen");
        } else if (isCssFs) {
          document.body.classList.remove("dash-fullscreen");
        } else {
          document.body.classList.add("dash-fullscreen");
          if (document.documentElement.requestFullscreen) {
            try { await document.documentElement.requestFullscreen(); } catch {}
          }
        }
        syncFsUi();
      });
      document.addEventListener("fullscreenchange", () => {
        if (!document.fullscreenElement) {
          document.body.classList.remove("dash-fullscreen");
        }
        syncFsUi();
      });
    }

    function buildMineralBar(row, sizeCls, minLabelPct) {
      const total = row.total || 0;
      if (!total) return `<div class="${sizeCls}"></div>`;
      const segs = [
        ["combat", "seg-combat", row.combat || 0],
        ["reserve", "seg-reserve", row.reserve || 0],
        ["repair", "seg-repair", row.repair || 0],
        ["other", "seg-other", row.other || 0],
      ];
      const title = `Включена: ${row.combat}, Резерв: ${row.reserve}, Ремонт: ${row.repair}, Прочие: ${row.other}`;
      const inner = segs
        .filter(([, , v]) => v > 0)
        .map(([, cls, v]) => {
          const pct = (v * 100) / total;
          const lbl = pct >= minLabelPct ? String(v) : "";
          return `<div class="mineral-seg ${cls}" style="width:${pct.toFixed(2)}%;">${lbl}</div>`;
        })
        .join("");
      return `<div class="${sizeCls}" title="${esc(title)}">${inner}</div>`;
    }

    function renderPie(pieItems, total) {
      const wrap = document.getElementById("dash-repairs-pie");
      if (!wrap) return;
      if (!total) {
        wrap.innerHTML = `<div class="muted-text txt-sm" style="padding:28px 0;">Техники в ремонте нет</div>`;
        return;
      }
      const nonZero = pieItems.filter((p) => p.count > 0);
      const cx = 104, cy = 104, r = 92;
      const svgParts = [];

      if (nonZero.length === 1) {
        const p = nonZero[0];
        svgParts.push(`<circle cx="${cx}" cy="${cy}" r="${r}" fill="${p.color}" stroke="#FFFFFF" stroke-width="2"></circle>`);
        svgParts.push(`<text x="${cx}" y="${cy + 5}" text-anchor="middle" font-size="14" font-weight="700" fill="#1C1917">${p.count}</text>`);
      } else {
        let angle = -Math.PI / 2;
        nonZero.forEach((p) => {
          const share = p.count / total;
          const sweep = share * Math.PI * 2;
          const end = angle + sweep;
          const mid = angle + sweep / 2;
          const x1 = cx + r * Math.cos(angle);
          const y1 = cy + r * Math.sin(angle);
          const x2 = cx + r * Math.cos(end);
          const y2 = cy + r * Math.sin(end);
          const large = sweep > Math.PI ? 1 : 0;
          svgParts.push(
            `<path d="M ${cx} ${cy} L ${x1.toFixed(2)} ${y1.toFixed(2)} A ${r} ${r} 0 ${large} 1 ${x2.toFixed(2)} ${y2.toFixed(2)} Z" fill="${p.color}" stroke="#FFFFFF" stroke-width="2"></path>`
          );
          const nr = share < 0.08 ? r * 0.72 : r * 0.56;
          const nx = cx + nr * Math.cos(mid);
          const ny = cy + nr * Math.sin(mid);
          svgParts.push(`<text x="${nx.toFixed(1)}" y="${(ny + 5).toFixed(1)}" text-anchor="middle" font-size="13" font-weight="700" fill="#1C1917">${p.count}</text>`);
          angle = end;
        });
      }

      const legendHtml = `<div class="legend-inline" style="margin-top:12px; justify-content:center;">` +
        nonZero.map((p) => `<span class="legend-item"><span class="stat-dot" style="background:${p.color};"></span>${esc(p.label)}</span>`).join("") +
        `</div>`;

      wrap.innerHTML = `<svg width="208" height="208" viewBox="0 0 208 208" aria-label="Ремонты по типам">${svgParts.join("")}</svg>${legendHtml}`;
    }

    function renderFpsChart(series, daysCount) {
      const wrap = document.getElementById("dash-fps-chart");
      if (!wrap) return;
      const maxVal = Math.max(1, ...series.map((s) => s.cases));
      const dense = daysCount >= 30;
      const cols = series.map((s, idx) => {
        const h = s.cases > 0 ? Math.max(10, Math.round((s.cases / maxVal) * 98)) : 3;
        const valTxt = s.cases > 0 ? String(s.cases) : "&nbsp;";
        const showLbl = !dense || idx === 0 || idx === series.length - 1 || idx % 5 === 0;
        const lblTxt = showLbl ? s.label : "&nbsp;";
        const cls = s.cases === 0 ? "fps-bar is-zero" : (s.is_today ? "fps-bar is-today" : "fps-bar");
        return `<div class="fps-col" title="${esc(s.label)}: ${s.cases} выезд.">
          <div class="fps-val tabular-nums">${valTxt}</div>
          <div class="fps-slot"><div class="${cls}" style="height:${h}px;"></div></div>
          <div class="fps-day-lbl tabular-nums">${lblTxt}</div>
        </div>`;
      }).join("");
      wrap.innerHTML = `
        <div class="fps-guides">
          <div class="fps-guide-line" style="top:0;"></div>
          <div class="fps-guide-line" style="top:52px;"></div>
        </div>
        <div class="fps-chart-cols">${cols}</div>`;
    }

    function render() {
      const m = data.meta;
      document.getElementById("dash-date-label").textContent = m.selected_date_genitive;
      const subPill = document.getElementById("dash-submitted-pill");
      const isPartial = m.submitted_count < m.expected_count;
      const missTitle = m.missing_psch_names && m.missing_psch_names.length
        ? `Не подали: ${m.missing_psch_names.join(", ")}`
        : "Все строевые записки сданы";
      subPill.title = missTitle;
      subPill.innerHTML = `<span class="submitted-dot ${isPartial ? "is-partial" : ""}"></span>Строевые записки: <strong class="tabular-nums">${m.submitted_count} из ${m.expected_count} ПСЧ</strong>`;

      const emptyBox = document.getElementById("dash-empty");
      const bodyBox = document.getElementById("dash-body");
      if (m.submitted_count === 0) {
        document.getElementById("dash-empty-text").textContent = `Строевые записки на ${m.selected_date_ru} ещё не сданы`;
        emptyBox.classList.remove("hidden");
        bodyBox.classList.add("hidden");
        return;
      }
      emptyBox.classList.add("hidden");
      bodyBox.classList.remove("hidden");

      // Ряд 1
      document.getElementById("kpi-onduty").textContent = data.staff.on_duty;
      document.getElementById("kpi-inbr").textContent = data.staff.in_br;
      document.getElementById("kpi-gdzs").textContent = data.staff.gdzs;

      document.getElementById("kpi-combat").textContent = data.fleet.combat;
      document.getElementById("kpi-reserve").textContent = data.fleet.reserve;
      document.getElementById("kpi-repair").textContent = data.fleet.repair;
      document.getElementById("kpi-other").textContent = data.fleet.other;

      document.getElementById("kpi-a-combat").textContent = data.aerial.combat;
      document.getElementById("kpi-a-reserve").textContent = data.aerial.reserve;
      document.getElementById("kpi-a-repair").textContent = data.aerial.repair;
      document.getElementById("kpi-a-other").textContent = data.aerial.other;

      // Ряд 2
      document.getElementById("kpi-duty-pct").textContent = `${data.staff.duty_pct}%`;
      document.getElementById("kpi-duty-sub").textContent = `${data.staff.on_duty} из ${data.staff.listed} по списку`;

      document.getElementById("kpi-serv-pct").textContent = `${data.fleet.serviceable_pct}%`;
      document.getElementById("kpi-serv-sub").textContent = `${data.fleet.serviceable} из ${data.fleet.total} машин`;

      const repPctEl = document.getElementById("kpi-rep-pct");
      repPctEl.textContent = `${data.fleet.repair_pct}%`;
      repPctEl.classList.toggle("is-rose", data.fleet.repair > 0);
      document.getElementById("kpi-rep-sub").textContent = `${data.fleet.repair} из ${data.fleet.total} машин`;

      // Ряд 3: Готовность по ПСО (без процентов справа)
      const psoList = document.getElementById("dash-pso-list");
      psoList.innerHTML = data.pso_readiness.map((g) => {
        const isOpen = expandedPsos.has(g.pso_id);
        const subHtml = isOpen
          ? `<div class="subbars-indent">` +
            g.pschs.map((p) => `<div>
              <div class="subbar-head"><span>${esc(p.name)}</span></div>
              ${buildMineralBar(p, "mineral-track-sm", 10)}
            </div>`).join("") +
            `</div>`
          : "";
        return `<div>
          <button type="button" class="pso-btn" data-toggle-pso="${g.pso_id}">
            <div class="pso-head-row">
              <span class="pso-name">${isOpen ? "▾" : "▸"} ${esc(g.name)}</span>
            </div>
            ${buildMineralBar(g, "mineral-track-lg", 9)}
          </button>
          ${subHtml}
        </div>`;
      }).join("");

      psoList.querySelectorAll("[data-toggle-pso]").forEach((btn) => {
        btn.addEventListener("click", () => {
          const pid = Number(btn.getAttribute("data-toggle-pso"));
          if (expandedPsos.has(pid)) expandedPsos.delete(pid);
          else expandedPsos.add(pid);
          render();
        });
      });

      // Ряд 3: ФПС
      const f = data.fps;
      document.getElementById("dash-fps-today-lbl").textContent = `За сегодня (${m.selected_date_ru})`;
      document.getElementById("dash-fps-t-cases").textContent = f.today.cases;
      document.getElementById("dash-fps-t-mh").textContent = formatHours(f.today.machine_hours);
      document.getElementById("dash-fps-t-ph").textContent = formatHours(f.today.person_hours);

      document.getElementById("dash-fps-period-lbl").textContent = `За ${f.days} дней (${f.date_from_short} – ${f.date_to_short})`;
      document.getElementById("dash-fps-p-cases").textContent = f.period.cases;
      document.getElementById("dash-fps-p-mh").textContent = formatHours(f.period.machine_hours);
      document.getElementById("dash-fps-p-ph").textContent = formatHours(f.period.person_hours);
      renderFpsChart(f.series, f.days);

      // Ряд 4: Ремонты и Без высотной
      renderPie(data.repairs.pie, data.repairs.total);
      const longs = data.repairs.long_over_30 || [];
      document.getElementById("dash-long-title").textContent = `Больше 30 дней (${longs.length})`;
      document.getElementById("dash-long-list").innerHTML = longs.length
        ? longs.map((item) => `<div class="long-item">
            <div>
              <strong>${esc(item.label)}</strong> · ${esc(item.model)}${item.plate ? ` <span class="muted-text">(${esc(item.plate)})</span>` : ""}
              <div class="txt-xs muted-text">${esc(item.unit_name)} · ${esc(item.pso_name)}</div>
            </div>
            <span class="long-days tabular-nums">${item.days} сут.</span>
          </div>`).join("")
        : `<div class="muted-text txt-sm">Простоев больше 30 дней нет</div>`;

      const uncov = data.uncovered_aerial || [];
      const uncovCard = document.getElementById("dash-uncovered-card");
      uncovCard.classList.toggle("card-edge-rose", uncov.length > 0);
      document.getElementById("dash-uncovered-title").textContent = `Без высотной в БР (${uncov.length} ПСЧ)`;
      document.getElementById("dash-uncovered-list").innerHTML = uncov.length
        ? uncov.map((u) => `<div class="long-item">
            <div><strong>${esc(u.unit_name)}</strong> <span class="muted-text">· ${esc(u.pso_name)}</span></div>
            <span class="txt-xs muted-text">${esc(u.status_summary)}</span>
          </div>`).join("")
        : `<div class="muted-text txt-sm">Во всех частях высотная техника в боевом расчёте</div>`;

      // Ссылки Отчёт →
      const psoQ = m.selected_pso_id ? `&pso=${m.selected_pso_id}` : "";
      document.getElementById("dash-repairs-link").href = `/repairs?date=${m.selected_date}${psoQ}`;
      document.getElementById("dash-aerial-link").href = `/aerial?date=${m.selected_date}${psoQ}`;
      const [fpsFrom, fpsTo] = presetRange(m.selected_date, "month");
      document.getElementById("dash-fps-link").href = `/fps?date_from=${fpsFrom}&date_to=${fpsTo}${psoQ}`;
    }

    async function reload() {
      const d = dateInp ? dateInp.value : data.meta.selected_date;
      const p = psoSel ? psoSel.value : data.meta.selected_pso_id;
      data = await fetchJson(`/api/dashboard/v2?date=${encodeURIComponent(d)}&pso=${encodeURIComponent(p)}&days=${fpsDays}`);
      render();
    }

    if (dateInp) dateInp.addEventListener("change", reload);
    if (psoSel) psoSel.addEventListener("change", reload);
    if (fpsSeg) {
      fpsSeg.querySelectorAll("[data-days]").forEach((btn) => {
        btn.addEventListener("click", () => {
          fpsDays = Number(btn.getAttribute("data-days"));
          fpsSeg.querySelectorAll(".seg-btn").forEach((b) => b.classList.toggle("is-active", b === btn));
          reload();
        });
      });
    }
    render();
  }

  /* ========================================================================
     ОБЩАЯ МОДАЛКА ИСТОРИИ МАШИНЫ (Ремонты + История по технике)
     ======================================================================== */
  let _historyModalBound = false;

  function buildVehicleCalendarHtml(dateFromIso, dateToIso, daysMap) {
    const [fy, fm] = dateFromIso.split("-").map(Number);
    const [ty, tm] = dateToIso.split("-").map(Number);
    const monthNames = ["Январь", "Февраль", "Март", "Апрель", "Май", "Июнь", "Июль", "Август", "Сентябрь", "Октябрь", "Ноябрь", "Декабрь"];
    const dows = ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"];
    const pad = (n) => String(n).padStart(2, "0");

    const blocks = [];
    let y = fy, m = fm;
    while (y < ty || (y === ty && m <= tm)) {
      const firstDay = new Date(Date.UTC(y, m - 1, 1));
      const daysInMonth = new Date(Date.UTC(y, m, 0)).getUTCDate();
      const offset = (firstDay.getUTCDay() + 6) % 7;
      let cells = dows.map((w) => `<div class="cal-dow">${w}</div>`).join("");
      for (let i = 0; i < offset; i++) cells += `<div></div>`;
      for (let d = 1; d <= daysInMonth; d++) {
        const iso = `${y}-${pad(m)}-${pad(d)}`;
        const inRange = iso >= dateFromIso && iso <= dateToIso;
        const rec = daysMap[iso];
        let cls = "st-miss";
        let tip = `${pad(d)}.${pad(m)}.${y}: нет записки`;
        if (rec) {
          cls = `st-${rec.canon}`;
          tip = `${pad(d)}.${pad(m)}.${y}: ${rec.status}${rec.reason ? ` — ${rec.reason}` : ""}`;
        }
        cells += `<div class="cal-day ${cls} ${inRange ? "" : "is-out"} tabular-nums" title="${esc(tip)}">${d}</div>`;
      }
      blocks.push(`<div class="cal-month">
        <div class="cal-month-title">${monthNames[m - 1]} ${y}</div>
        <div class="cal-days">${cells}</div>
      </div>`);
      m += 1;
      if (m > 12) { m = 1; y += 1; }
    }
    return blocks.join("");
  }

  function bindVehicleHistoryModalClose() {
    if (_historyModalBound) return;
    const modal = document.getElementById("th-modal");
    const modalClose = document.getElementById("th-m-close");
    if (!modal) return;
    _historyModalBound = true;
    if (modalClose) modalClose.addEventListener("click", () => modal.classList.remove("is-open"));
    modal.addEventListener("click", (ev) => { if (ev.target === modal) modal.classList.remove("is-open"); });
    document.addEventListener("keydown", (ev) => { if (ev.key === "Escape") modal.classList.remove("is-open"); });
  }

  async function openVehicleHistoryModal(vid, opts) {
    const modal = document.getElementById("th-modal");
    if (!modal) return;
    bindVehicleHistoryModalClose();
    const o = opts || {};
    const params = new URLSearchParams();
    if (o.dateFrom) params.set("date_from", o.dateFrom);
    if (o.dateTo) params.set("date_to", o.dateTo);
    if (o.pso) params.set("pso", String(o.pso));
    if (o.psch) params.set("psch", String(o.psch));
    params.set("include_other", o.includeOther === false ? "0" : "1");

    const res = await fetchJson(`/api/tech-history/${vid}?${params.toString()}`);
    const v = res.vehicle;
    document.getElementById("th-m-title").textContent = `${v.label} — ${v.model}`;
    document.getElementById("th-m-sub").textContent = `${v.plate ? `${v.plate} · ` : ""}${v.unit_name} · ${v.pso_name} · ${res.meta.date_from_ru} – ${res.meta.date_to_ru}`;

    const sub = v.submitted_days || 0;
    const c = v.counts;
    const parts = [
      ["В расчёте", c.combat, "var(--sem-ok)"],
      ["Резерв", c.reserve, "var(--sem-info)"],
      ["ТО / выкл.", c.other, "var(--sem-warn)"],
      ["Ремонт", c.repair, "var(--sem-err)"],
    ];
    document.getElementById("th-m-bar").innerHTML = sub > 0
      ? parts.filter(([, cnt]) => cnt > 0).map(([, cnt, col]) => `<div style="width:${((cnt * 100) / sub).toFixed(2)}%; background:${col};"></div>`).join("")
      : "";
    document.getElementById("th-m-legend").innerHTML = parts.map(([lbl, cnt, col]) => {
      const pct = sub > 0 ? Math.round((cnt * 100) / sub) : 0;
      return `<span class="legend-item"><span class="stat-dot" style="background:${col};"></span>${lbl}: <strong>${cnt} дн.</strong> (${pct}%)</span>`;
    }).join("");

    const eps = v.episodes || [];
    document.getElementById("th-m-ep-title").textContent = `Список ремонтов (${eps.length})`;
    document.getElementById("th-m-episodes").innerHTML = eps.length
      ? `<table class="simple-table" style="min-width:540px;">
          <thead><tr><th>#</th><th>Даты</th><th class="num-right">Дней</th><th>Примечание</th><th>Причина</th></tr></thead>
          <tbody>${eps.map((e, i) => {
            const tags = [];
            if (e.is_carry_over) tags.push(`<span class="rbadge badge-muted">Начался раньше (с ${esc(e.full_start_ru)})</span>`);
            if (e.is_ongoing) tags.push(`<span class="rbadge badge-err">Идёт сейчас</span>`);
            if (e.quick_return_gap !== null) tags.push(`<span class="rbadge badge-warn-sem">Повторно через ${e.quick_return_gap} дн.</span>`);
            const dur = e.is_carry_over ? `${e.days_in_period} дн. (всего ${e.full_days} дн.)` : `${e.days_in_period} дн.`;
            return `<tr>
              <td class="tabular-nums">${i + 1}</td>
              <td class="tabular-nums">${esc(e.start_ru)} – ${esc(e.end_ru)}</td>
              <td class="num-right tabular-nums">${dur}</td>
              <td style="display:flex; flex-wrap:wrap; gap:4px;">${tags.join("") || "—"}</td>
              <td>${esc(e.reason || "—")}</td>
            </tr>`;
          }).join("")}</tbody>
        </table>`
      : `<div class="muted-text txt-sm">Эпизодов ремонта за период не было.</div>`;

    document.getElementById("th-m-calendar").innerHTML = buildVehicleCalendarHtml(
      res.meta.date_from,
      res.meta.date_to,
      v.days_map || {}
    );
    modal.classList.add("is-open");
  }

  /* ========================================================================
     2. ОТЧЁТ ПО РЕМОНТУ
     ======================================================================== */
  function initRepairs() {
    const root = document.getElementById("repairs-app");
    if (!root) return;
    let data = readJson("repairs-init-data");
    if (!data) return;

    const dateInp = document.getElementById("rep-date");
    const psoSel = document.getElementById("rep-pso");
    const daysSeg = document.getElementById("rep-days-seg");
    const showEmptyChk = document.getElementById("rep-show-empty");
    const includeOtherChk = document.getElementById("rep-include-other");
    const searchInp = document.getElementById("rep-search");
    const selCard = document.getElementById("rep-selected-card");
    const selSearchInp = document.getElementById("rep-sel-search");
    const chipBtn = document.getElementById("rep-matrix-chip");

    let minDays = data.meta.min_days || 0;
    let matrixFilter = null; // { psoId, unitId, typeId, label }
    const expandedPsos = new Set();
    let sortKey = "days";
    let sortDir = -1;
    let selSortKey = "days";
    let selSortDir = -1;

    function renderMatrix() {
      const wrap = document.getElementById("rep-matrix-wrap");
      const cols = data.columns || [];
      const rows = data.matrix_rows || [];
      if (!cols.length && !rows.length) {
        wrap.innerHTML = `<div class="muted-text txt-sm" style="padding:12px 0;">Техники в ремонте по выбранным условиям нет.</div>`;
        return;
      }

      const thCols = cols.map((c) => `<th>${esc(c.code)}</th>`).join("");
      const isSel = (psoId, unitId, typeId) =>
        matrixFilter &&
        matrixFilter.psoId === psoId &&
        matrixFilter.unitId === unitId &&
        matrixFilter.typeId === typeId;

      function cellHtml(rep, fleet, psoId, unitId, typeId, label) {
        if (!rep && !data.meta.show_empty) return `<td><span class="muted-text">—</span></td>`;
        if (!rep) return `<td><span class="muted-text">0</span></td>`;
        const allBroken = fleet > 0 && rep === fleet;
        const selCls = isSel(psoId, unitId, typeId) ? "is-selected" : "";
        const repBadge = allBroken ? `<span class="rbadge badge-err">${rep}</span>` : `<strong>${rep}</strong>`;
        return `<td>
          <button type="button" class="matrix-cell-btn ${selCls}" data-mf-pso="${psoId}" data-mf-unit="${unitId}" data-mf-type="${typeId}" data-mf-label="${esc(label)}">
            ${repBadge}
            <span class="matrix-sub">из ${fleet}</span>
          </button>
        </td>`;
      }

      let bodyRows = [];
      rows.forEach((pr) => {
        const isOpen = expandedPsos.has(pr.pso_id);
        const tds = cols.map((c) => {
          const cell = pr.cells[String(c.id)] || { rep: 0, fleet: 0 };
          return cellHtml(cell.rep, cell.fleet, pr.pso_id, 0, c.id, `${pr.name} / ${c.code}`);
        }).join("");
        bodyRows.push(`<tr class="matrix-pso-row">
          <td><button type="button" class="btn-link-muted" data-rep-pso-toggle="${pr.pso_id}" style="padding:0; font-weight:600; font-size:13px;">${isOpen ? "▾" : "▸"} ${esc(pr.name)}</button></td>
          ${tds}
          ${cellHtml(pr.repair_total, pr.fleet_total, pr.pso_id, 0, 0, pr.name)}
        </tr>`);
        if (isOpen) {
          pr.pschs.forEach((ur) => {
            const utds = cols.map((c) => {
              const cell = ur.cells[String(c.id)] || { rep: 0, fleet: 0 };
              return cellHtml(cell.rep, cell.fleet, pr.pso_id, ur.unit_id, c.id, `${ur.name} / ${c.code}`);
            }).join("");
            bodyRows.push(`<tr class="matrix-psch-row">
              <td style="padding-left:24px;">${esc(ur.name)}</td>
              ${utds}
              ${cellHtml(ur.repair_total, ur.fleet_total, pr.pso_id, ur.unit_id, 0, ur.name)}
            </tr>`);
          });
        }
      });

      const tot = data.totals;
      const totTds = cols.map((c) => {
        const cell = tot.cells[String(c.id)] || { rep: 0, fleet: 0 };
        return cellHtml(cell.rep, cell.fleet, 0, 0, c.id, c.code);
      }).join("");
      bodyRows.push(`<tr class="matrix-total-row">
        <td>${esc(tot.label)}</td>
        ${totTds}
        ${cellHtml(tot.repair_total, tot.fleet_total, 0, 0, 0, tot.label)}
      </tr>`);

      wrap.innerHTML = `<table class="matrix-table">
        <thead><tr><th>Подразделение</th>${thCols}<th>Всего в ремонте</th></tr></thead>
        <tbody>${bodyRows.join("")}</tbody>
      </table>`;

      wrap.querySelectorAll("[data-rep-pso-toggle]").forEach((btn) => {
        btn.addEventListener("click", () => {
          const pid = Number(btn.getAttribute("data-rep-pso-toggle"));
          if (expandedPsos.has(pid)) expandedPsos.delete(pid);
          else expandedPsos.add(pid);
          renderMatrix();
        });
      });

      wrap.querySelectorAll(".matrix-cell-btn").forEach((btn) => {
        btn.addEventListener("click", () => {
          const next = {
            psoId: Number(btn.getAttribute("data-mf-pso")),
            unitId: Number(btn.getAttribute("data-mf-unit")),
            typeId: Number(btn.getAttribute("data-mf-type")),
            label: btn.getAttribute("data-mf-label"),
          };
          if (isSel(next.psoId, next.unitId, next.typeId)) matrixFilter = null;
          else matrixFilter = next;
          renderMatrix();
          renderList();
        });
      });
    }

    function buildRepairTableHtml(list, sKey, sDir, attrName) {
      if (!list.length) {
        return `<div class="muted-text txt-sm" style="padding:12px 0;">Подходящих машин нет.</div>`;
      }
      const rowsHtml = list.map((it) => {
        const bCls = it.days > 30 ? "badge-err" : (it.days > 15 ? "badge-warn-sem" : "badge-muted");
        return `<tr class="clickable-row" data-rep-vid="${it.vehicle_id}" title="Открыть историю ремонтов и статусов">
          <td>
            <div class="veh-type">${esc(it.type_code)} <span class="muted-text" style="font-weight:400;">· ${esc(it.model)}${it.plate ? ` • ${esc(it.plate)}` : ""}</span></div>
            <div class="veh-meta">${esc(it.unit_name)} · ${esc(it.pso_name)}</div>
          </td>
          <td class="tabular-nums">${esc(it.since_ru || "—")}</td>
          <td class="tabular-nums">${esc(it.expected_end_ru || "—")}</td>
          <td class="num-right"><span class="rbadge ${bCls} tabular-nums">${it.days} сут.</span></td>
          <td>${esc(it.reason || "—")}</td>
        </tr>`;
      }).join("");
      return `<table class="simple-table" style="min-width:680px;">
        <thead>
          <tr>
            <th>Машина</th>
            <th class="sort-th" ${attrName}="since">Поставлена ${sKey === "since" ? (sDir > 0 ? "↑" : "↓") : ""}</th>
            <th>План окончания</th>
            <th class="num-right sort-th" ${attrName}="days">В ремонте ${sKey === "days" ? (sDir > 0 ? "↑" : "↓") : ""}</th>
            <th>Причина</th>
          </tr>
        </thead>
        <tbody>${rowsHtml}</tbody>
      </table>`;
    }

    function bindRepairRowClicks(wrap) {
      wrap.querySelectorAll("[data-rep-vid]").forEach((tr) => {
        tr.addEventListener("click", () => {
          const vid = Number(tr.getAttribute("data-rep-vid"));
          openVehicleHistoryModal(vid, {
            dateTo: data.meta.selected_date,
            includeOther: true,
          });
        });
      });
    }

    function renderSelectedBlock() {
      if (!selCard) return;
      if (!matrixFilter) {
        selCard.classList.add("hidden");
        return;
      }
      selCard.classList.remove("hidden");
      const q = (selSearchInp ? selSearchInp.value : "").trim().toLowerCase();
      let list = (data.items || []).filter((it) => {
        if (matrixFilter.psoId && it.pso_id !== matrixFilter.psoId) return false;
        if (matrixFilter.unitId && it.unit_id !== matrixFilter.unitId) return false;
        if (matrixFilter.typeId && it.type_id !== matrixFilter.typeId) return false;
        return true;
      });
      if (q) {
        list = list.filter((it) =>
          `${it.type_code} ${it.model} ${it.plate} ${it.unit_name} ${it.pso_name} ${it.reason}`.toLowerCase().includes(q)
        );
      }
      list.sort((a, b) => {
        if (selSortKey === "since") return selSortDir * (a.since_iso || "").localeCompare(b.since_iso || "");
        return selSortDir * (a.days - b.days);
      });
      document.getElementById("rep-sel-title").textContent = `Техника в ремонте (${list.length})`;
      chipBtn.textContent = `${matrixFilter.label} ✕`;
      const wrap = document.getElementById("rep-sel-wrap");
      wrap.innerHTML = buildRepairTableHtml(list, selSortKey, selSortDir, "data-sel-sort");
      wrap.querySelectorAll("[data-sel-sort]").forEach((th) => {
        th.addEventListener("click", () => {
          const k = th.getAttribute("data-sel-sort");
          if (selSortKey === k) selSortDir *= -1;
          else { selSortKey = k; selSortDir = -1; }
          renderSelectedBlock();
        });
      });
      bindRepairRowClicks(wrap);
    }

    function renderList() {
      renderSelectedBlock();
      const q = (searchInp ? searchInp.value : "").trim().toLowerCase();
      const threshold = minDays >= 30 ? 30 : 15;
      let list = (data.items || []).filter((it) => it.days > threshold);
      if (q) {
        list = list.filter((it) =>
          `${it.type_code} ${it.model} ${it.plate} ${it.unit_name} ${it.pso_name} ${it.reason}`.toLowerCase().includes(q)
        );
      }
      list.sort((a, b) => {
        if (sortKey === "since") return sortDir * (a.since_iso || "").localeCompare(b.since_iso || "");
        return sortDir * (a.days - b.days);
      });

      document.getElementById("rep-list-title").textContent = `Длительный ремонт (${list.length})`;
      document.getElementById("rep-list-sub").textContent = threshold === 30 ? "больше 30 суток" : "больше 15 суток";
      const wrap = document.getElementById("rep-list-wrap");
      wrap.innerHTML = buildRepairTableHtml(list, sortKey, sortDir, "data-rep-sort");
      wrap.querySelectorAll("[data-rep-sort]").forEach((th) => {
        th.addEventListener("click", () => {
          const k = th.getAttribute("data-rep-sort");
          if (sortKey === k) sortDir *= -1;
          else { sortKey = k; sortDir = -1; }
          renderList();
        });
      });
      bindRepairRowClicks(wrap);
    }

    function renderAll() {
      document.getElementById("rep-date-label").textContent = data.meta.selected_date_genitive;
      document.getElementById("rep-kpi-total").textContent = data.kpi.total_repairs;
      document.getElementById("rep-kpi-fleet").textContent = `из ${data.kpi.total_fleet} машин`;
      document.getElementById("rep-kpi-pct").textContent = `${data.kpi.pct}%`;
      document.getElementById("rep-kpi-bar").style.width = `${Math.min(100, data.kpi.pct)}%`;
      const ex = document.getElementById("rep-excel-btn");
      if (ex) {
        const io = data.meta.include_other ? 1 : 0;
        ex.href = `/repairs/excel?date=${data.meta.selected_date}&pso=${data.meta.selected_pso_id}&over_days=${minDays}&show_all=${data.meta.show_empty ? 1 : 0}&include_other=${io}`;
      }
      renderMatrix();
      renderList();
    }

    async function reload() {
      const d = dateInp ? dateInp.value : data.meta.selected_date;
      const p = psoSel ? psoSel.value : data.meta.selected_pso_id;
      const se = showEmptyChk && showEmptyChk.checked ? 1 : 0;
      const io = includeOtherChk && includeOtherChk.checked ? 1 : 0;
      matrixFilter = null;
      data = await fetchJson(`/api/repairs?date=${encodeURIComponent(d)}&pso=${encodeURIComponent(p)}&min_days=${minDays}&show_empty=${se}&include_other=${io}`);
      renderAll();
    }

    if (dateInp) dateInp.addEventListener("change", reload);
    if (psoSel) psoSel.addEventListener("change", reload);
    if (showEmptyChk) showEmptyChk.addEventListener("change", reload);
    if (includeOtherChk) includeOtherChk.addEventListener("change", reload);
    if (searchInp) searchInp.addEventListener("input", renderList);
    if (selSearchInp) selSearchInp.addEventListener("input", renderSelectedBlock);
    if (chipBtn) chipBtn.addEventListener("click", () => { matrixFilter = null; renderMatrix(); renderList(); });
    if (daysSeg) {
      daysSeg.querySelectorAll("[data-min]").forEach((btn) => {
        btn.addEventListener("click", () => {
          minDays = Number(btn.getAttribute("data-min"));
          daysSeg.querySelectorAll(".seg-btn").forEach((b) => b.classList.toggle("is-active", b === btn));
          reload();
        });
      });
    }
    renderAll();
  }

  /* ========================================================================
     3. ВЫСОТНАЯ ТЕХНИКА
     ======================================================================== */
  function initAerial() {
    const root = document.getElementById("aerial-app");
    if (!root) return;
    let data = readJson("aerial-init-data");
    if (!data) return;

    const dateInp = document.getElementById("aer-date");
    const psoSel = document.getElementById("aer-pso");
    const modeSeg = document.getElementById("aer-mode-seg");
    const searchInp = document.getElementById("aer-search");
    const unitChip = document.getElementById("aer-unit-chip");

    let mode = "repair";
    let selectedUnitId = 0;
    let selectedUnitName = "";
    let sortKey = "days";
    let sortDir = -1;

    function renderTable() {
      const q = (searchInp ? searchInp.value : "").trim().toLowerCase();
      let list = (data.items || []).slice();

      if (selectedUnitId) {
        list = list.filter((x) => x.unit_id === selectedUnitId);
        unitChip.textContent = `Часть: ${selectedUnitName} ✕`;
        unitChip.classList.remove("hidden");
      } else {
        unitChip.classList.add("hidden");
        if (mode === "repair") list = list.filter((x) => x.canon === "repair");
        else if (mode === "no_cover") list = list.filter((x) => x.canon === "repair" && x.is_uncovered);
      }

      if (q) {
        list = list.filter((x) =>
          `${x.type_code} ${x.model} ${x.plate} ${x.unit_name} ${x.pso_name} ${x.reason} ${x.status}`.toLowerCase().includes(q)
        );
      }

      list.sort((a, b) => {
        if (sortKey === "since") return sortDir * (a.since_iso || "").localeCompare(b.since_iso || "");
        return sortDir * ((a.days || -1) - (b.days || -1));
      });

      document.getElementById("aer-table-title").textContent = `Высотная техника (${list.length})`;
      const wrap = document.getElementById("aer-table-wrap");
      if (!list.length) {
        wrap.innerHTML = `<div class="muted-text txt-sm" style="padding:12px 0;">Машин по выбранному фильтру нет.</div>`;
        return;
      }

      const rowsHtml = list.map((it) => {
        let stateHtml = "";
        if (it.canon === "repair") {
          const d = it.days || 0;
          const bCls = d >= 30 ? "badge-err" : (d >= 8 ? "badge-warn-sem" : "badge-muted");
          stateHtml = `<span class="rbadge ${bCls} tabular-nums">Ремонт (${d} сут.)</span>`;
        } else if (it.canon === "combat") {
          stateHtml = `<span class="rbadge badge-ok">В расчёте</span>`;
        } else if (it.canon === "reserve") {
          stateHtml = `<span class="rbadge badge-info">${esc(it.status)}</span>`;
        } else {
          stateHtml = `<span class="rbadge badge-warn-sem">${esc(it.status)}</span>`;
        }
        return `<tr class="${it.is_uncovered ? "row-no-cover" : ""}">
          <td>
            <div class="veh-type">${esc(it.type_code)} <span class="muted-text" style="font-weight:400;">· ${esc(it.model)}${it.plate ? ` • ${esc(it.plate)}` : ""}</span></div>
            <div class="veh-meta">${esc(it.unit_name)} · ${esc(it.pso_name)} ${it.is_uncovered ? `<span class="rbadge badge-err" style="margin-left:6px;">Нет высотной в БР</span>` : ""}</div>
          </td>
          <td class="tabular-nums">${esc(it.since_ru || "—")}</td>
          <td>${stateHtml}</td>
          <td>${esc(it.reason || "—")}</td>
        </tr>`;
      }).join("");

      wrap.innerHTML = `<table class="simple-table" style="min-width:640px;">
        <thead>
          <tr>
            <th>Машина</th>
            <th class="sort-th" data-aer-sort="since">Поставлена ${sortKey === "since" ? (sortDir > 0 ? "↑" : "↓") : ""}</th>
            <th class="sort-th" data-aer-sort="days">Состояние ${sortKey === "days" ? (sortDir > 0 ? "↑" : "↓") : ""}</th>
            <th>Причина / примечание</th>
          </tr>
        </thead>
        <tbody>${rowsHtml}</tbody>
      </table>`;

      wrap.querySelectorAll("[data-aer-sort]").forEach((th) => {
        th.addEventListener("click", () => {
          const k = th.getAttribute("data-aer-sort");
          if (sortKey === k) sortDir *= -1;
          else { sortKey = k; sortDir = -1; }
          renderTable();
        });
      });
    }

    function renderAll() {
      const s = data.summary;
      document.getElementById("aer-date-label").textContent = data.meta.selected_date_genitive;
      document.getElementById("aer-cnt-repair").textContent = s.repair;
      document.getElementById("aer-cnt-nocover").textContent = s.no_cover_repair;
      document.getElementById("aer-cnt-all").textContent = s.total;
      document.getElementById("aer-total").textContent = s.total;
      document.getElementById("aer-s-combat").textContent = s.combat;
      document.getElementById("aer-s-reserve").textContent = s.reserve;
      document.getElementById("aer-s-other").textContent = s.other;
      document.getElementById("aer-s-repair").textContent = s.repair;

      const bar = document.getElementById("aer-bar");
      if (s.total > 0) {
        bar.innerHTML = [
          [s.combat, "var(--sem-ok)"],
          [s.reserve, "var(--sem-info)"],
          [s.other, "var(--sem-warn)"],
          [s.repair, "var(--sem-err)"],
        ].filter(([v]) => v > 0)
         .map(([v, col]) => `<div style="width:${((v * 100) / s.total).toFixed(2)}%; background:${col};"></div>`)
         .join("");
      } else {
        bar.innerHTML = "";
      }

      const uncov = data.uncovered_units || [];
      const alertEl = document.getElementById("aer-alert");
      const alertTitle = document.getElementById("aer-alert-title");
      const alertBody = document.getElementById("aer-alert-body");
      alertEl.classList.toggle("card-edge-err", uncov.length > 0);
      alertEl.classList.toggle("card-edge-ok", uncov.length === 0);
      if (uncov.length > 0) {
        alertTitle.textContent = `Нет высотной техники в боевом расчёте (${uncov.length} ПСЧ)`;
        alertBody.innerHTML = uncov.map((u) => {
          const act = selectedUnitId === u.unit_id ? "is-active" : "";
          return `<button type="button" class="chip-btn ${act}" data-aer-unit="${u.unit_id}" data-aer-uname="${esc(u.unit_name)}">${esc(u.unit_name)} · ${esc(u.pso_name)}</button>`;
        }).join("");
        alertBody.querySelectorAll("[data-aer-unit]").forEach((btn) => {
          btn.addEventListener("click", () => {
            const uid = Number(btn.getAttribute("data-aer-unit"));
            if (selectedUnitId === uid) { selectedUnitId = 0; selectedUnitName = ""; }
            else { selectedUnitId = uid; selectedUnitName = btn.getAttribute("data-aer-uname"); }
            renderAll();
          });
        });
      } else {
        alertTitle.textContent = "Во всех частях с высотной техникой есть исправные машины в боевом расчёте";
        alertBody.innerHTML = "";
      }
      renderTable();
    }

    async function reload() {
      const d = dateInp ? dateInp.value : data.meta.selected_date;
      const p = psoSel ? psoSel.value : data.meta.selected_pso_id;
      selectedUnitId = 0;
      selectedUnitName = "";
      data = await fetchJson(`/api/aerial?date=${encodeURIComponent(d)}&pso=${encodeURIComponent(p)}`);
      renderAll();
    }

    if (dateInp) dateInp.addEventListener("change", reload);
    if (psoSel) psoSel.addEventListener("change", reload);
    if (searchInp) searchInp.addEventListener("input", renderTable);
    if (unitChip) unitChip.addEventListener("click", () => { selectedUnitId = 0; selectedUnitName = ""; renderAll(); });
    if (modeSeg) {
      modeSeg.querySelectorAll("[data-mode]").forEach((btn) => {
        btn.addEventListener("click", () => {
          mode = btn.getAttribute("data-mode");
          selectedUnitId = 0;
          selectedUnitName = "";
          modeSeg.querySelectorAll(".seg-btn").forEach((b) => b.classList.toggle("is-active", b === btn));
          renderAll();
        });
      });
    }
    renderAll();
  }

  /* ========================================================================
     4. ИСТОРИЯ ПО ТЕХНИКЕ
     ======================================================================== */
  function initTechHistory() {
    const root = document.getElementById("history-app");
    if (!root) return;
    let data = readJson("history-init-data");
    if (!data) return;

    const presetSeg = document.getElementById("th-preset-seg");
    const fromInp = document.getElementById("th-from");
    const toInp = document.getElementById("th-to");
    const psoSel = document.getElementById("th-pso");
    const pschSel = document.getElementById("th-psch");
    const typeSel = document.getElementById("th-type");
    const onlyRepChk = document.getElementById("th-only-rep");
    const includeOtherChk = document.getElementById("th-include-other");
    const searchInp = document.getElementById("th-search");

    if (window.bindPsoPschFilter) window.bindPsoPschFilter(psoSel, pschSel);

    let sortKey = "repair_days";
    let sortDir = -1;

    async function openModal(vid) {
      await openVehicleHistoryModal(vid, {
        dateFrom: fromInp.value,
        dateTo: toInp.value,
        pso: psoSel ? psoSel.value : 0,
        psch: pschSel ? pschSel.value : 0,
        includeOther: true,
      });
    }

    function renderTable() {
      const q = (searchInp ? searchInp.value : "").trim().toLowerCase();
      const tVal = typeSel ? typeSel.value : "all";
      const onlyRep = onlyRepChk ? onlyRepChk.checked : false;

      let list = (data.items || []).slice();
      if (tVal !== "all") list = list.filter((x) => x.type_group === tVal);
      if (onlyRep) list = list.filter((x) => x.repair_count > 0);
      if (q) {
        list = list.filter((x) =>
          `${x.label} ${x.model} ${x.plate} ${x.unit_name} ${x.pso_name}`.toLowerCase().includes(q)
        );
      }

      list.sort((a, b) => sortDir * ((a[sortKey] || 0) - (b[sortKey] || 0)));

      document.getElementById("th-range-label").textContent = `${data.meta.date_from_ru} – ${data.meta.date_to_ru}`;
      document.getElementById("th-table-title").textContent = `Техника за период (${list.length})`;
      const wrap = document.getElementById("th-table-wrap");
      if (!list.length) {
        wrap.innerHTML = `<div class="muted-text txt-sm" style="padding:12px 0;">Данных по технике за выбранный период нет.</div>`;
        return;
      }

      const rowsHtml = list.map((it) => {
        const repBadge = it.repair_days > 0
          ? `<span class="rbadge ${it.repair_days >= 30 ? "badge-err" : (it.repair_days >= 8 ? "badge-warn-sem" : "badge-muted")} tabular-nums">${it.repair_days} дн.</span> <span class="muted-text txt-xs tabular-nums">(${it.repair_pct}%)</span>`
          : `<span class="muted-text">—</span>`;
        const qrHtml = it.quick_returns > 0
          ? `<strong style="color:var(--sem-err);" class="tabular-nums">${it.quick_returns}</strong>`
          : `<span class="muted-text">—</span>`;
        const nowCls = it.now_canon === "repair" ? "badge-err" : (it.now_canon === "combat" ? "badge-ok" : (it.now_canon === "reserve" ? "badge-info" : "badge-muted"));
        return `<tr data-th-vid="${it.vehicle_id}" style="cursor:pointer;">
          <td>
            <div class="veh-type">${esc(it.label)} <span class="muted-text" style="font-weight:400;">· ${esc(it.model)}${it.plate ? ` • ${esc(it.plate)}` : ""}</span></div>
            <div class="veh-meta">${esc(it.unit_name)} · ${esc(it.pso_name)}</div>
          </td>
          <td class="num-right tabular-nums">${it.repair_count || "—"}</td>
          <td class="num-right">${repBadge}</td>
          <td class="num-right tabular-nums">${it.longest_days ? `${it.longest_days} дн.` : "—"}</td>
          <td class="num-right">${qrHtml}</td>
          <td><span class="rbadge ${nowCls}">${esc(it.now_label)}</span></td>
        </tr>`;
      }).join("");

      wrap.innerHTML = `<table class="simple-table" style="min-width:740px;">
        <thead>
          <tr>
            <th>Машина</th>
            <th class="num-right sort-th" data-th-sort="repair_count">Ремонтов ${sortKey === "repair_count" ? (sortDir > 0 ? "↑" : "↓") : ""}</th>
            <th class="num-right sort-th" data-th-sort="repair_days">Дней в ремонте ${sortKey === "repair_days" ? (sortDir > 0 ? "↑" : "↓") : ""}</th>
            <th class="num-right">Самый долгий</th>
            <th class="num-right sort-th" data-th-sort="quick_returns">Повторно за 3 дня ${sortKey === "quick_returns" ? (sortDir > 0 ? "↑" : "↓") : ""}</th>
            <th>Сейчас</th>
          </tr>
        </thead>
        <tbody>${rowsHtml}</tbody>
      </table>`;

      wrap.querySelectorAll("[data-th-sort]").forEach((th) => {
        th.addEventListener("click", () => {
          const k = th.getAttribute("data-th-sort");
          if (sortKey === k) sortDir *= -1;
          else { sortKey = k; sortDir = -1; }
          renderTable();
        });
      });

      wrap.querySelectorAll("[data-th-vid]").forEach((tr) => {
        tr.addEventListener("click", () => openModal(Number(tr.getAttribute("data-th-vid"))));
      });
    }

    async function reload() {
      let f = fromInp.value;
      let t = toInp.value;
      if (f && t && f > t) { [f, t] = [t, f]; fromInp.value = f; toInp.value = t; }
      const p = psoSel ? psoSel.value : 0;
      const u = pschSel ? pschSel.value : 0;
      const io = includeOtherChk && includeOtherChk.checked ? 1 : 0;
      data = await fetchJson(`/api/tech-history?date_from=${encodeURIComponent(f)}&date_to=${encodeURIComponent(t)}&pso=${p}&psch=${u}&include_other=${io}`);
      renderTable();
    }

    if (presetSeg) {
      presetSeg.querySelectorAll("[data-preset]").forEach((btn) => {
        btn.addEventListener("click", () => {
          const [f, t] = presetRange(data.meta.current_duty_date, btn.getAttribute("data-preset"));
          fromInp.value = f;
          toInp.value = t;
          presetSeg.querySelectorAll(".seg-btn").forEach((b) => b.classList.toggle("is-active", b === btn));
          reload();
        });
      });
    }
    const clearPreset = () => presetSeg && presetSeg.querySelectorAll(".seg-btn").forEach((b) => b.classList.remove("is-active"));
    if (fromInp) fromInp.addEventListener("change", () => { clearPreset(); reload(); });
    if (toInp) toInp.addEventListener("change", () => { clearPreset(); reload(); });
    if (psoSel) psoSel.addEventListener("change", reload);
    if (pschSel) pschSel.addEventListener("change", reload);
    if (typeSel) typeSel.addEventListener("change", renderTable);
    if (onlyRepChk) onlyRepChk.addEventListener("change", renderTable);
    if (includeOtherChk) includeOtherChk.addEventListener("change", reload);
    if (searchInp) searchInp.addEventListener("input", renderTable);
    bindVehicleHistoryModalClose();

    renderTable();
  }

  /* ========================================================================
     5. ПРИВЛЕЧЕНИЕ В ФПС
     ======================================================================== */
  function initFpsAnalytics() {
    const root = document.getElementById("fps-analytics-app");
    if (!root) return;
    let data = readJson("fps-init-data");
    if (!data) return;

    const presetSeg = document.getElementById("fps-preset-seg");
    const fromInp = document.getElementById("fps-from");
    const toInp = document.getElementById("fps-to");
    const psoSel = document.getElementById("fps-pso");
    const pschSel = document.getElementById("fps-psch");
    const expandedPsos = new Set();
    let clickedMonth = null;

    if (window.bindPsoPschFilter) window.bindPsoPschFilter(psoSel, pschSel);

    function renderChart() {
      const wrap = document.getElementById("fps-mchart");
      const months = data.months || [];
      const maxVal = Math.max(1, ...months.map((m) => m.cases));
      const allIn = months.every((m) => m.in_range);
      document.getElementById("fps-chart-title").textContent = `Динамика по месяцам (${data.meta.year})`;
      document.getElementById("fps-mchart-legend").classList.toggle("hidden", allIn);

      const cols = months.map((m) => {
        const h = m.cases > 0 ? Math.max(12, Math.round((m.cases / maxVal) * 124)) : 3;
        const cls = m.cases === 0 ? "mchart-bar is-zero" : (m.in_range ? "mchart-bar is-in" : "mchart-bar");
        return `<button type="button" class="mchart-col" data-m-num="${m.month}" data-m-start="${m.start_iso}" data-m-end="${m.end_iso}" title="${esc(m.label)}: ${m.cases} выезд.">
          <div class="mchart-val tabular-nums">${m.cases > 0 ? m.cases : "&nbsp;"}</div>
          <div class="mchart-slot"><div class="${cls}" style="height:${h}px;"></div></div>
          <div class="mchart-lbl">${esc(m.label)}</div>
        </button>`;
      }).join("");

      wrap.innerHTML = `
        <div class="fps-guides" style="top:20px; height:128px;">
          <div class="fps-guide-line" style="top:0;"></div>
          <div class="fps-guide-line" style="top:64px;"></div>
        </div>
        <div class="mchart-cols">${cols}</div>`;

      wrap.querySelectorAll("[data-m-num]").forEach((btn) => {
        btn.addEventListener("click", () => {
          const mNum = Number(btn.getAttribute("data-m-num"));
          if (clickedMonth === mNum) {
            clickedMonth = null;
            const [f, t] = presetRange(data.meta.current_duty_date, "year");
            fromInp.value = f;
            toInp.value = t;
            if (presetSeg) presetSeg.querySelectorAll(".seg-btn").forEach((b) => b.classList.toggle("is-active", b.getAttribute("data-preset") === "year"));
          } else {
            clickedMonth = mNum;
            fromInp.value = btn.getAttribute("data-m-start");
            toInp.value = btn.getAttribute("data-m-end");
            if (presetSeg) presetSeg.querySelectorAll(".seg-btn").forEach((b) => b.classList.remove("is-active"));
          }
          reload();
        });
      });
    }

    function renderTables() {
      const unitsWrap = document.getElementById("fps-units-wrap");
      const units = data.by_units || [];
      if (!units.length) {
        unitsWrap.innerHTML = `<div class="muted-text txt-sm" style="padding:12px 0;">Привлечений за выбранный период нет.</div>`;
      } else {
        const rows = [];
        units.forEach((g) => {
          const isOpen = expandedPsos.has(g.pso_id);
          rows.push(`<tr class="matrix-pso-row">
            <td><button type="button" class="btn-link-muted" data-fps-pso-toggle="${g.pso_id}" style="padding:0; font-weight:600; font-size:13px;">${isOpen ? "▾" : "▸"} ${esc(g.name)}</button></td>
            <td class="num-right tabular-nums">${g.cases}</td>
            <td class="num-right tabular-nums">${formatHours(g.machine_hours)}</td>
            <td class="num-right tabular-nums">${formatHours(g.person_hours)}</td>
          </tr>`);
          if (isOpen) {
            g.pschs.forEach((p) => {
              rows.push(`<tr class="matrix-psch-row">
                <td style="padding-left:24px;">${esc(p.name)}</td>
                <td class="num-right tabular-nums">${p.cases}</td>
                <td class="num-right tabular-nums">${formatHours(p.machine_hours)}</td>
                <td class="num-right tabular-nums">${formatHours(p.person_hours)}</td>
              </tr>`);
            });
          }
        });
        rows.push(`<tr class="matrix-total-row">
          <td>${data.meta.selected_pso_id ? "Итого" : "Всего по гарнизону"}</td>
          <td class="num-right tabular-nums">${data.kpi.cases}</td>
          <td class="num-right tabular-nums">${formatHours(data.kpi.machine_hours)}</td>
          <td class="num-right tabular-nums">${formatHours(data.kpi.person_hours)}</td>
        </tr>`);
        unitsWrap.innerHTML = `<table class="simple-table" style="min-width:540px;">
          <thead><tr><th>Подразделение</th><th class="num-right">Случаев</th><th class="num-right">Машино-часы</th><th class="num-right">Человеко-часы</th></tr></thead>
          <tbody>${rows.join("")}</tbody>
        </table>`;
        unitsWrap.querySelectorAll("[data-fps-pso-toggle]").forEach((btn) => {
          btn.addEventListener("click", () => {
            const pid = Number(btn.getAttribute("data-fps-pso-toggle"));
            if (expandedPsos.has(pid)) expandedPsos.delete(pid);
            else expandedPsos.add(pid);
            renderTables();
          });
        });
      }

      const extWrap = document.getElementById("fps-ext-wrap");
      const exts = data.by_external || [];
      if (!exts.length) {
        extWrap.innerHTML = `<div class="muted-text txt-sm" style="padding:12px 0;">Данных по частям ФПС за выбранный период нет.</div>`;
      } else {
        extWrap.innerHTML = `<table class="simple-table" style="min-width:540px;">
          <thead><tr><th>Часть ФПС</th><th class="num-right">Случаев</th><th class="num-right">Машино-часы</th><th class="num-right">Человеко-часы</th></tr></thead>
          <tbody>${exts.map((e) => `<tr>
            <td><strong>${esc(e.name)}</strong>${e.district ? `<div class="veh-meta">${esc(e.district)}</div>` : ""}</td>
            <td class="num-right tabular-nums">${e.cases}</td>
            <td class="num-right tabular-nums">${formatHours(e.machine_hours)}</td>
            <td class="num-right tabular-nums">${formatHours(e.person_hours)}</td>
          </tr>`).join("")}</tbody>
        </table>`;
      }
    }

    function renderAll() {
      document.getElementById("fps-range-label").textContent = `${data.meta.date_from_ru} – ${data.meta.date_to_ru}`;
      document.getElementById("fps-kpi-cases").textContent = data.kpi.cases;
      document.getElementById("fps-kpi-mh").textContent = formatHours(data.kpi.machine_hours);
      document.getElementById("fps-kpi-ph").textContent = formatHours(data.kpi.person_hours);
      const kmEl = document.getElementById("fps-kpi-km");
      if (kmEl) kmEl.textContent = `${(data.kpi.mileage_km || 0).toFixed(1).replace(/\.0$/, "")} км`;
      const ex = document.getElementById("fps-excel-btn");
      if (ex) {
        ex.href = `/fps/excel?date_from=${data.meta.date_from}&date_to=${data.meta.date_to}&pso=${data.meta.selected_pso_id}&psch=${data.meta.selected_psch_id}`;
      }
      renderChart();
      renderTables();
    }

    async function reload() {
      let f = fromInp.value;
      let t = toInp.value;
      if (f && t && f > t) { [f, t] = [t, f]; fromInp.value = f; toInp.value = t; }
      const p = psoSel ? psoSel.value : 0;
      const u = pschSel ? pschSel.value : 0;
      data = await fetchJson(`/api/fps?date_from=${encodeURIComponent(f)}&date_to=${encodeURIComponent(t)}&pso=${p}&psch=${u}`);
      renderAll();
    }

    if (presetSeg) {
      presetSeg.querySelectorAll("[data-preset]").forEach((btn) => {
        btn.addEventListener("click", () => {
          clickedMonth = null;
          const [f, t] = presetRange(data.meta.current_duty_date, btn.getAttribute("data-preset"));
          fromInp.value = f;
          toInp.value = t;
          presetSeg.querySelectorAll(".seg-btn").forEach((b) => b.classList.toggle("is-active", b === btn));
          reload();
        });
      });
    }
    const clearPreset = () => {
      clickedMonth = null;
      if (presetSeg) presetSeg.querySelectorAll(".seg-btn").forEach((b) => b.classList.remove("is-active"));
    };
    if (fromInp) fromInp.addEventListener("change", () => { clearPreset(); reload(); });
    if (toInp) toInp.addEventListener("change", () => { clearPreset(); reload(); });
    if (psoSel) psoSel.addEventListener("change", reload);
    if (pschSel) pschSel.addEventListener("change", reload);

    renderAll();
  }

  initDashboard();
  initRepairs();
  initAerial();
  initTechHistory();
  initFpsAnalytics();
})();
