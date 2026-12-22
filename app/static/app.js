/* Клиентская интерактивность экранов и общие хелперы без внешних библиотек */

window.bindPsoPschFilter = function (psoSel, pschSel) {
  if (!psoSel || !pschSel) return;
  function syncParts() {
    for (const opt of pschSel.options) {
      opt.hidden = psoSel.value !== "0" && opt.value !== "0" && opt.dataset.pso !== psoSel.value;
    }
    if (pschSel.selectedOptions[0] && pschSel.selectedOptions[0].hidden) {
      pschSel.value = "0";
    }
  }
  psoSel.addEventListener("change", syncParts);
  syncParts();
};

(function () {
  // Сворачивание / разворачивание сайдбара
  const appLayout = document.getElementById("app-layout");
  const collapseBtn = document.getElementById("sidebar-collapse-btn");
  const expandBtn = document.getElementById("sidebar-expand-btn");
  if (appLayout) {
    try {
      if (localStorage.getItem("sz_sidebar_collapsed") === "1") {
        appLayout.classList.add("sidebar-collapsed");
      }
    } catch {}
    const setCollapsed = (flag) => {
      appLayout.classList.toggle("sidebar-collapsed", flag);
      try { localStorage.setItem("sz_sidebar_collapsed", flag ? "1" : "0"); } catch {}
    };
    if (collapseBtn) collapseBtn.addEventListener("click", () => setCollapsed(true));
    if (expandBtn) expandBtn.addEventListener("click", () => setCollapsed(false));
  }

  // Принудительный CAPSLOCK на полях с фамилиями (.input-upper)
  document.querySelectorAll(".input-upper").forEach((inp) => {
    const toUpper = () => {
      const s = inp.selectionStart;
      const e = inp.selectionEnd;
      const up = inp.value.toUpperCase();
      if (inp.value !== up) {
        inp.value = up;
        if (s !== null && e !== null) {
          try { inp.setSelectionRange(s, e); } catch {}
        }
      }
    };
    inp.addEventListener("input", toUpper);
    inp.addEventListener("blur", toUpper);
  });

  // Закрытие списка экспорта в боковой панели по Escape
  document.addEventListener("keydown", (ev) => {
    if (ev.key === "Escape") {
      document.querySelectorAll("details.side-export[open]").forEach((menu) => menu.removeAttribute("open"));
    }
  });

  // Клик по ссылке ПСО внутри summary не должен дёргать сворачивание перед переходом
  document.querySelectorAll("summary .pso-link").forEach((link) => {
    if (link.tagName === "A") {
      link.addEventListener("click", (ev) => ev.stopPropagation());
    }
  });

  // Кнопка просмотра оснащения (в режиме чтения и в истории записок)
  document.querySelectorAll("[data-toggle-equip]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const targetId = btn.getAttribute("data-toggle-equip");
      const row = targetId ? document.getElementById(targetId) : null;
      if (row) row.classList.toggle("hidden");
    });
  });

  const datePicker = document.getElementById("archive-date-picker");
  if (datePicker) {
    const prevDateVal = datePicker.value;
    datePicker.addEventListener("change", () => {
      if (!datePicker.value) return;
      if (window.__stroyevayaHasDirty && window.__stroyevayaHasDirty()) {
        if (!window.confirm("Есть несохранённые изменения. Перейти на другую дату без сохранения?")) {
          datePicker.value = prevDateVal;
          return;
        }
      }
      window.__stroyevayaAllowLeave = true;
      const u = new URL(window.location.href);
      u.searchParams.set("date", datePicker.value);
      u.searchParams.delete("ok");
      window.location = u.toString();
    });
  }

  const form = document.getElementById("psch-form");
  if (!form) return;
  const todayIso = form.getAttribute("data-today-iso") || "";

  const toggleExtended = document.getElementById("toggle-extended");
  const extendedPanel = document.getElementById("extended-panel");
  const guardSubtitle = document.getElementById("guard-subtitle-part");
  const extDisableNotice = document.getElementById("ext-disable-notice");

  function isRowOpenEdit(vid) {
    const ed = document.querySelector(`.v-edit-${vid}`);
    return Boolean(ed && !ed.classList.contains("hidden"));
  }

  function syncExtendedVisibility() {
    if (!toggleExtended) return;
    const show = toggleExtended.checked;

    document.querySelectorAll("tr[data-vehicle-row]").forEach((tr) => {
      const vid = tr.getAttribute("data-vid");
      const eqRow = document.getElementById(`equip-row-${vid}`);
      if (eqRow) {
        eqRow.classList.toggle("hidden", !(show && isRowOpenEdit(vid)));
      }
    });
    document.querySelectorAll("[data-toggle-equip]").forEach((btn) => {
      btn.classList.toggle("hidden", !show);
      if (!show) {
        const targetId = btn.getAttribute("data-toggle-equip");
        const eqRow = targetId ? document.getElementById(targetId) : null;
        if (eqRow) eqRow.classList.add("hidden");
      }
    });

    if (extendedPanel) {
      extendedPanel.classList.toggle("hidden", !show);
    }
    if (guardSubtitle) {
      guardSubtitle.classList.toggle("hidden", !show);
    }
    const lbl = document.getElementById("toggle-ext-label");
    if (lbl) lbl.classList.toggle("is-on", show);
    if (extDisableNotice) {
      const wasExt = toggleExtended.getAttribute("data-orig-extended") === "1";
      extDisableNotice.classList.toggle("hidden", !(wasExt && !show));
    }
  }

  if (toggleExtended) {
    toggleExtended.addEventListener("change", () => {
      syncExtendedVisibility();
      recalcAll();
    });
    syncExtendedVisibility();
  }

  if (!form.hasAttribute("action")) return;

  function openRowEdit(vid) {
    const rowTr = document.getElementById(`veh-row-${vid}`);
    if (rowTr) rowTr.classList.add("row-editing");
    document.querySelectorAll(`.v-view-${vid}`).forEach((el) => el.classList.add("hidden"));
    document.querySelectorAll(`.v-edit-${vid}`).forEach((el) => el.classList.remove("hidden"));
    if (toggleExtended && toggleExtended.checked) {
      const eqRow = document.getElementById(`equip-row-${vid}`);
      if (eqRow) eqRow.classList.remove("hidden");
    }
  }

  function closeRowEdit(vid) {
    const rowTr = document.getElementById(`veh-row-${vid}`);
    if (rowTr) rowTr.classList.remove("row-editing");
    document.querySelectorAll(`.v-edit-${vid}`).forEach((el) => el.classList.add("hidden"));
    document.querySelectorAll(`.v-view-${vid}`).forEach((el) => el.classList.remove("hidden"));
    const eqRow = document.getElementById(`equip-row-${vid}`);
    if (eqRow) eqRow.classList.add("hidden");
  }

  document.querySelectorAll("[data-edit-btn]").forEach((btn) => {
    btn.addEventListener("click", () => openRowEdit(btn.getAttribute("data-edit-btn")));
  });

  document.querySelectorAll("[data-done-btn]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const vid = btn.getAttribute("data-done-btn");
      updateRowViewFromInputs(vid);
      closeRowEdit(vid);
      recalcAll();
    });
  });

  document.querySelectorAll("[data-cancel-btn]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const vid = btn.getAttribute("data-cancel-btn");
      document.querySelectorAll(`[data-vid="${vid}"][data-orig]`).forEach((inp) => {
        inp.value = inp.getAttribute("data-orig");
      });
      syncVpSelect(vid);
      updateRowViewFromInputs(vid);
      closeRowEdit(vid);
      recalcAll();
    });
  });

  function filterVpOptions(vid) {
    const vpSel = document.getElementById(`v_${vid}_vp_source_vehicle_id`);
    if (!vpSel) return;
    for (const opt of vpSel.options) {
      const candVid = opt.getAttribute("data-cand-vid");
      if (!candVid) continue;
      const st = (document.getElementById(`v_${candVid}_status`) || {}).value || "";
      const cr = parseInt((document.getElementById(`v_${candVid}_crew_count`) || {}).value || "0", 10) || 0;
      const ok = st === "Включено" && cr > 0;
      const isSelected = vpSel.value === candVid;
      opt.hidden = !ok && !isSelected;
      opt.disabled = !ok && !isSelected;
    }
  }

  function syncVpSelect(vid) {
    const stSel = document.getElementById(`v_${vid}_status`);
    const vpWrap = document.getElementById(`vp_wrap_${vid}`);
    if (stSel && vpWrap) {
      vpWrap.classList.toggle("hidden", stSel.value !== "ВП");
    }
    filterVpOptions(vid);
  }

  function statusPillClass(st) {
    if (st === "Включено") return "status-pill st-on";
    if (st === "ВП") return "status-pill st-vp";
    if (st.startsWith("Резерв")) return "status-pill st-res";
    if (st === "Ремонт") return "status-pill st-rem";
    return "status-pill st-other";
  }

  function updateRowViewFromInputs(vid) {
    const stSel = document.getElementById(`v_${vid}_status`);
    const vpSel = document.getElementById(`v_${vid}_vp_source_vehicle_id`);
    const leaderInp = document.getElementById(`v_${vid}_crew_leader`);
    const crewInp = document.getElementById(`v_${vid}_crew_count`);
    const gdzsInp = document.getElementById(`v_${vid}_gdzs_count`);
    const orderInp = document.getElementById(`v_${vid}_dispatch_order`);
    const reasonInp = document.getElementById(`v_${vid}_comment_reason`);
    const dateInp = document.getElementById(`v_${vid}_comment_date`);
    const endDateInp = document.getElementById(`v_${vid}_repair_expected_end_date`);
    const endWrap = document.getElementById(`repair_end_wrap_${vid}`);
    if (endWrap && stSel) {
      endWrap.classList.toggle("hidden", stSel.value !== "Ремонт");
    }

    const setTxt = (id, val) => {
      const el = document.getElementById(id);
      if (el) el.textContent = val;
    };
    if (orderInp) setTxt(`view_order_${vid}`, orderInp.value.trim() || "—");
    if (leaderInp) {
      const lVal = leaderInp.value.trim();
      const rowTr = document.getElementById(`veh-row-${vid}`);
      const cat = rowTr ? (rowTr.getAttribute("data-cat") || "") : "";
      const isFire = cat === "MAIN" || cat === "SPECIAL";
      const stVal = stSel ? stSel.value : "";
      const needDash = (!lVal || lVal === "-") && isFire && stVal === "Включено";
      const leaderEl = document.getElementById(`view_leader_${vid}`);
      if (leaderEl) {
        const isBlank = !lVal || lVal === "-";
        leaderEl.textContent = !isBlank ? lVal : (needDash ? "—" : "");
        leaderEl.classList.toggle("comment-muted", isBlank);
      }
    }
    if (crewInp) setTxt(`view_crew_${vid}`, crewInp.value.trim() || "0");
    if (gdzsInp) setTxt(`view_gdzs_${vid}`, gdzsInp.value.trim() || "0");
    if (stSel) {
      const pill = document.getElementById(`view_status_${vid}`);
      if (pill) {
        pill.textContent = stSel.value;
        pill.classList.remove("st-on", "st-vp", "st-res", "st-rem", "st-other");
        pill.classList.add(...statusPillClass(stSel.value).split(" "));
      }
    }
    if (reasonInp || dateInp || stSel) {
      const rTxt = reasonInp ? reasonInp.value.trim() : "";
      const dTxt = dateInp ? dateInp.value.trim() : "";
      let displayReason = rTxt;
      if (stSel && stSel.value === "ВП" && vpSel && vpSel.value) {
        const opt = vpSel.options[vpSel.selectedIndex];
        const vpCode = opt ? (opt.getAttribute("data-code") || "").trim() : "";
        if (vpCode) {
          displayReason = rTxt ? `пер. с ${vpCode}; ${rTxt}` : `пер. с ${vpCode}`;
        }
      }
      const reasonEl = document.getElementById(`view_reason_${vid}`);
      if (reasonEl) {
        reasonEl.textContent = displayReason;
      }
      if (dTxt) {
        const parts = dTxt.split("-");
        let dateLabel = parts.length === 3 ? `${parts[2]}.${parts[1]}.${parts[0]}` : dTxt;
        const edTxt = endDateInp ? endDateInp.value.trim() : "";
        if (stSel && stSel.value === "Ремонт" && edTxt) {
          const ep = edTxt.split("-");
          const edLabel = ep.length === 3 ? `${ep[2]}.${ep[1]}.${ep[0]}` : edTxt;
          dateLabel += ` (план до ${edLabel})`;
        }
        setTxt(`view_date_${vid}`, dateLabel);
      } else {
        setTxt(`view_date_${vid}`, "");
      }
    }

    // Предупреждение на строке об оставленном экипаже
    const warnBox = document.getElementById(`row_warn_${vid}`);
    if (warnBox && stSel && crewInp) {
      const c = parseInt(crewInp.value || "0", 10) || 0;
      const g = gdzsInp ? (parseInt(gdzsInp.value || "0", 10) || 0) : 0;
      const showWarn = stSel.value !== "Включено" && (c > 0 || g > 0);
      warnBox.classList.toggle("hidden", !showWarn);
      if (showWarn) {
        warnBox.textContent = `⚠ В «${stSel.value}» указан экипаж ${c}/${g} — в отчёт не попадёт`;
      }
    }
  }

  function numVal(name) {
    const el = form.querySelector(`[name="${name}"]`);
    if (!el) return 0;
    const v = parseInt(el.value || "0", 10);
    return isNaN(v) ? 0 : Math.max(0, v);
  }

  function crewErrorJs(status, cat, crew, gdzs, leader) {
    const hasLeader = !["", "-", "—", "–"].includes((leader || "").trim());
    if (Math.min(crew, gdzs) < 0 || gdzs > crew) {
      return "ГДЗС должно быть от нуля до численности экипажа.";
    }
    if (status !== "Включено") {
      if (hasLeader || crew || gdzs) {
        return `В статусе «${status}» уберите старшего и отдельный экипаж.`;
      }
    } else if (crew === 0 && hasLeader) {
      return "При нулевом экипаже старший на машине не указывается.";
    } else if (cat === "MAIN" || cat === "SPECIAL") {
      if (crew === 0) {
        return "Для включённой пожарной машины укажите экипаж.";
      }
    }
    return null;
  }

  function recalcAll() {
    const isExt = toggleExtended ? toggleExtended.checked : true;
    const liveWarnings = [];

    document.querySelectorAll("tr[data-vehicle-row]").forEach((tr) => {
      const vid = parseInt(tr.getAttribute("data-vid") || "0", 10);
      const cat = tr.getAttribute("data-cat") || "";
      const shortCode = tr.getAttribute("data-short") || "";
      const orderEl = document.getElementById(`v_${vid}_dispatch_order`);
      const ordTxt = orderEl ? orderEl.value.trim() : "";
      const codeLbl = ordTxt ? `${shortCode}-${ordTxt}` : shortCode;
      const st = (document.getElementById(`v_${vid}_status`) || {}).value || "";
      const crew = parseInt((document.getElementById(`v_${vid}_crew_count`) || {}).value || "0", 10) || 0;
      const gdzsEl = document.getElementById(`v_${vid}_gdzs_count`);
      const gdzs = gdzsEl ? (parseInt(gdzsEl.value || "0", 10) || 0) : 0;
      const leader = (document.getElementById(`v_${vid}_crew_leader`) || {}).value || "";
      const err = crewErrorJs(st, cat, crew, gdzs, leader);
      if (err) {
        liveWarnings.push(`${codeLbl}: ${err}`);
      }
      if (isExt && st === "Включено" && (cat === "MAIN" || cat === "SPECIAL")) {
        const sAir = numVal(`v_${vid}_sizod_air_count`);
        const sAirRes = numVal(`v_${vid}_sizod_air_reserve_count`);
        const sOx = numVal(`v_${vid}_sizod_oxygen_count`);
        const sOxRes = numVal(`v_${vid}_sizod_oxygen_reserve_count`);
        if (gdzs > sAir + sOx) {
          liveWarnings.push(`${codeLbl}: аппаратов СИЗОД в расчёте (${sAir + sOx}) меньше численности ГДЗС (${gdzs}).`);
        }
        if (gdzs >= 1 && sAirRes + sOxRes === 0) {
          liveWarnings.push(`${codeLbl}: не указан резервный СИЗОД на машине.`);
        }
      }
    });

    const auth = numVal("staff_authorized");
    const listed = numVal("staff_listed");
    const reg = numVal("staff_present_regular");

    if (auth > 0 && listed > auth) {
      liveWarnings.push(`По списку (${listed}) больше, чем по штату (${auth}).`);
    }

    let attTotal = 0;
    let disp = 0;
    if (isExt) {
      attTotal =
        numVal("attached_nk") +
        numVal("attached_disp") +
        numVal("attached_ko") +
        numVal("attached_drivers") +
        numVal("attached_firefighters");
      const attDisplay = document.getElementById("attached-total-display");
      if (attDisplay) attDisplay.textContent = `+${attTotal}`;

      const absSum =
        numVal("absent_vacation") +
        numVal("absent_sick") +
        numVal("absent_trip") +
        numVal("absent_other");
      const listedCalc = reg + absSum;
      const bal1 = document.getElementById("bal-listed");
      if (bal1) {
        if (listed === listedCalc) {
          bal1.classList.add("hidden");
          bal1.textContent = "";
        } else {
          bal1.classList.remove("hidden");
          bal1.textContent = `По списку: ${listedCalc} из ${listed} (расх. ${Math.abs(listed - listedCalc)})`;
          liveWarnings.push(`По списку ${listed}, налицо ${reg} + отсутствуют ${absSum} (расх. ${Math.abs(listed - listedCalc)}).`);
        }
      }

      const nkEl = form.querySelector('[name="nk_status"]');
      const nkRaw = nkEl ? nkEl.value.trim() : "";
      const nkParsed = /^\d+$/.test(nkRaw) ? parseInt(nkRaw, 10) : -1;
      const nkNum = nkParsed >= 0 && nkParsed <= 5 ? nkParsed : 0;
      disp = numVal("dispatchers_count");
      const ko = numVal("ko_count");
      const drv = numVal("drivers_count");
      const ff = numVal("firefighters_count");
      const rolesSum = nkNum + disp + ko + drv + ff;
      const bal2 = document.getElementById("bal-roles");
      if (bal2) {
        if (reg === rolesSum) {
          bal2.classList.add("hidden");
          bal2.textContent = "";
        } else {
          bal2.classList.remove("hidden");
          bal2.textContent = `По должностям: ${rolesSum} из ${reg} (расх. ${Math.abs(reg - rolesSum)})`;
          liveWarnings.push(`Налицо ${reg}, по должностям ${rolesSum} (расх. ${Math.abs(reg - rolesSum)}).`);
        }
      }
    } else if (listed > 0 && reg > listed) {
      liveWarnings.push(`Налицо (${reg}) больше, чем по списку (${listed}).`);
    }

    // Боевой расчёт с машин (пожарные для итога, вся включённая техника для контроля налицо)
    let combatCrew = 0;
    let combatGdzs = 0;
    let allIncludedCrew = 0;
    document.querySelectorAll("tr[data-vehicle-row]").forEach((tr) => {
      const vid = parseInt(tr.getAttribute("data-vid") || "0", 10);
      const cat = tr.getAttribute("data-cat") || "";
      const st = (document.getElementById(`v_${vid}_status`) || {}).value || "";
      const crew = parseInt((document.getElementById(`v_${vid}_crew_count`) || {}).value || "0", 10) || 0;
      const gdzsEl = document.getElementById(`v_${vid}_gdzs_count`);
      const gdzs = gdzsEl ? (parseInt(gdzsEl.value || "0", 10) || 0) : 0;

      if (st === "Включено") {
        allIncludedCrew += crew;
        if (cat === "MAIN" || cat === "SPECIAL") {
          combatCrew += crew;
          combatGdzs += gdzs;
        }
      }
    });

    if (isExt) {
      const maxCombat = Math.max(0, reg + attTotal - disp - numVal("attached_disp"));
      if (allIncludedCrew > maxCombat) {
        liveWarnings.push(`На машинах (${allIncludedCrew} чел.) больше, чем налицо без диспетчеров (${maxCombat} чел.).`);
      }
    } else if (allIncludedCrew > reg) {
      liveWarnings.push(`На машинах (${allIncludedCrew} чел.) больше, чем налицо (${reg} чел.).`);
    }

    const warnBox = document.getElementById("bal-live-warnings");
    const warnList = document.getElementById("bal-live-warnings-list");
    if (warnBox && warnList) {
      warnList.innerHTML = "";
      liveWarnings.forEach((w) => {
        const li = document.createElement("li");
        li.textContent = w;
        warnList.appendChild(li);
      });
      warnBox.classList.toggle("hidden", liveWarnings.length === 0);
    }

    const bal3 = document.getElementById("bal-combat");
    if (bal3) {
      bal3.innerHTML = `В боевом расчёте: <strong>${combatCrew}</strong> · ГДЗС: <strong>${combatGdzs}</strong>`;
    }

    const allowedRedStatuses = new Set(["Включено", "Резерв", "Резерв (ЛСО)", "Резерв (ЛСБ)"]);
    const liveVpLinked = new Set();
    document.querySelectorAll("tr[data-vehicle-row]").forEach((tr) => {
      const vid = tr.getAttribute("data-vid") || "";
      filterVpOptions(vid);
      const st = (document.getElementById(`v_${vid}_status`) || {}).value || "";
      const vpSrc = (document.getElementById(`v_${vid}_vp_source_vehicle_id`) || {}).value || "";
      if (st === "ВП") {
        liveVpLinked.add(vid);
        if (vpSrc) liveVpLinked.add(vpSrc);
      }
    });
    document.querySelectorAll("[data-redeploy-btn]").forEach((btn) => {
      const vid = btn.getAttribute("data-redeploy-btn") || "";
      const dir = btn.getAttribute("data-dir") || "NONE";
      const hasTargets = btn.getAttribute("data-has-targets") === "1";
      const dbVpLocked = btn.getAttribute("data-db-vp-locked") === "1";
      const st = (document.getElementById(`v_${vid}_status`) || {}).value || "";
      const vpLocked = dbVpLocked || liveVpLinked.has(vid);
      const canRed = dir === "NONE" && hasTargets && !vpLocked && allowedRedStatuses.has(st);
      btn.disabled = !canRed;
      if (!canRed) {
        if (!hasTargets) btn.title = "Нет других ПСЧ в ПСО";
        else if (vpLocked) btn.title = "Сначала снимите связи ВП и подайте изменения";
        else btn.title = `Нельзя передать в статусе «${st}»`;
      } else {
        btn.removeAttribute("title");
      }
    });
  }

  function crewBlockingErrorJs(status, cat, crew, gdzs, leader, vpSrc) {
    const hasLeader = !["", "-", "—", "–"].includes((leader || "").trim());
    if (Math.min(crew, gdzs) < 0 || gdzs > crew) {
      return "ГДЗС должно быть от нуля до численности экипажа.";
    }
    if (status === "ВП") {
      if (hasLeader || crew || gdzs) {
        return "В статусе «ВП» уберите старшего и отдельный экипаж.";
      }
      if (!vpSrc) {
        return "Для статуса «ВП» выберите машину расчёта (донора).";
      }
      return null;
    }
    if (status === "Включено") {
      if (crew === 0 && hasLeader) {
        return "При нулевом экипаже старший на машине не указывается.";
      }
      if ((cat === "MAIN" || cat === "SPECIAL") && crew === 0) {
        return "Для включённой пожарной машины укажите экипаж.";
      }
    }
    return null;
  }

  form.querySelectorAll("select[id$='_status']").forEach((stEl) => {
    stEl.dataset.prevStatus = stEl.value;
  });

  form.querySelectorAll("input, select, textarea").forEach((el) => {
    const vid = el.getAttribute("data-vid");
    el.addEventListener("input", () => {
      if (vid) updateRowViewFromInputs(vid);
      recalcAll();
    });
    el.addEventListener("change", () => {
      if (vid) {
        if (el.name === `v_${vid}_status`) {
          const prevSt = el.dataset.prevStatus || el.dataset.orig || "";
          if (el.value === "Ремонт") {
            const dateEl = document.getElementById(`v_${vid}_comment_date`);
            const reasonEl = document.getElementById(`v_${vid}_comment_reason`);
            const fromBad = ["ТО-1", "ТО-2", "Выключена", "ВП"].includes(prevSt);
            if (dateEl && (!dateEl.value || fromBad) && todayIso) {
              dateEl.value = todayIso;
            }
            if (reasonEl && fromBad) {
              reasonEl.value = "";
            }
          } else {
            const endEl = document.getElementById(`v_${vid}_repair_expected_end_date`);
            if (endEl) endEl.value = "";
          }
          el.dataset.prevStatus = el.value;
        }
        syncVpSelect(vid);
        updateRowViewFromInputs(vid);
      }
      recalcAll();
    });
  });

  // Клиентская проверка всех строк перед отправкой, чтобы не терять ввод
  form.addEventListener("submit", (ev) => {
    const errBox = document.getElementById("client-submit-error");
    if (errBox) {
      errBox.classList.add("hidden");
      errBox.innerHTML = "";
    }
    document.querySelectorAll("tr.row-error").forEach((r) => r.classList.remove("row-error"));

    const ordersSeen = new Map();
    const errors = [];
    const badRows = [];

    document.querySelectorAll("tr[data-vehicle-row]").forEach((tr) => {
      const vid = tr.getAttribute("data-vid");
      const cat = tr.getAttribute("data-cat") || "";
      const shortCode = tr.getAttribute("data-short") || "";
      const vehLabel = tr.getAttribute("data-label") || shortCode;
      const st = (document.getElementById(`v_${vid}_status`) || {}).value || "";
      const crew = parseInt((document.getElementById(`v_${vid}_crew_count`) || {}).value || "0", 10);
      const gdzsEl = document.getElementById(`v_${vid}_gdzs_count`);
      const gdzs = gdzsEl ? parseInt(gdzsEl.value || "0", 10) : 0;
      const leader = (document.getElementById(`v_${vid}_crew_leader`) || {}).value || "";
      const vpSrc = (document.getElementById(`v_${vid}_vp_source_vehicle_id`) || {}).value || "";
      let rowHasErr = false;

      const pushRowErr = (msg) => {
        errors.push(msg);
        rowHasErr = true;
      };

      if (isNaN(crew) || isNaN(gdzs) || crew < 0 || gdzs < 0) {
        pushRowErr(`${vehLabel}: численность Л/С и ГДЗС должна быть неотрицательной.`);
      } else if (gdzs > crew) {
        pushRowErr(`${vehLabel}: ГДЗС (${gdzs}) не может превышать Л/С (${crew}).`);
      } else {
        const blk = crewBlockingErrorJs(st, cat, crew, gdzs, leader, vpSrc);
        if (blk) {
          pushRowErr(`${vehLabel}: ${blk}`);
        } else if (st === "ВП" && vpSrc) {
          if (vpSrc === vid) {
            pushRowErr(`${vehLabel}: нельзя выбрать саму машину донором ВП.`);
          } else {
            const donorSt = (document.getElementById(`v_${vpSrc}_status`) || {}).value || "";
            const donorCr = parseInt((document.getElementById(`v_${vpSrc}_crew_count`) || {}).value || "0", 10) || 0;
            if (donorSt !== "Включено" || donorCr <= 0) {
              pushRowErr(`${vehLabel}: источник водителя должен быть включён в расчёт с ненулевым экипажем.`);
            }
          }
        }
      }

      const commentDate = ((document.getElementById(`v_${vid}_comment_date`) || {}).value || "").trim();
      const commentReason = ((document.getElementById(`v_${vid}_comment_reason`) || {}).value || "").trim();
      const expectedEnd = ((document.getElementById(`v_${vid}_repair_expected_end_date`) || {}).value || "").trim();
      if (commentDate && todayIso && commentDate > todayIso) {
        pushRowErr(`${vehLabel}: дата не может быть в будущем.`);
      }
      if (st === "Ремонт") {
        if (!commentDate) {
          pushRowErr(`${vehLabel}: для статуса «Ремонт» укажите дату вывода в ремонт.`);
        }
        if (["", "-", "—", "–"].includes(commentReason)) {
          pushRowErr(`${vehLabel}: для статуса «Ремонт» укажите причину.`);
        }
        if (commentDate && expectedEnd && expectedEnd < commentDate) {
          pushRowErr(`${vehLabel}: примерная дата окончания ремонта не может быть раньше даты постановки.`);
        }
      }

      const orderEl = document.getElementById(`v_${vid}_dispatch_order`);
      if (orderEl && orderEl.value.trim()) {
        const ord = parseInt(orderEl.value.trim(), 10);
        if (isNaN(ord) || ord < 1) {
          pushRowErr(`${vehLabel}: ход выезда должен быть положительным числом.`);
        } else {
          const typeId = tr.getAttribute("data-type-id") || shortCode;
          const key = `${typeId}:${ord}`;
          if (ordersSeen.has(key)) {
            pushRowErr(`Ход выезда ${shortCode}-${ord} указан у двух машин (${ordersSeen.get(key)} и ${vehLabel}).`);
          } else {
            ordersSeen.set(key, vehLabel);
          }
        }
      }

      if (rowHasErr) {
        badRows.push(tr);
      }
    });

    if (errors.length > 0) {
      ev.preventDefault();
      window.__stroyevayaAllowLeave = false;
      if (errBox) {
        if (errors.length === 1) {
          errBox.textContent = errors[0];
        } else {
          const title = document.createElement("strong");
          title.textContent = "Проверьте заполнение формы:";
          const ul = document.createElement("ul");
          ul.style.cssText = "margin:4px 0 0 18px; padding:0;";
          errors.forEach((msg) => {
            const li = document.createElement("li");
            li.textContent = msg;
            ul.appendChild(li);
          });
          errBox.appendChild(title);
          errBox.appendChild(ul);
        }
        errBox.classList.remove("hidden");
      }
      badRows.forEach((tr) => {
        openRowEdit(tr.getAttribute("data-vid"));
        tr.classList.add("row-error");
      });
      if (badRows[0]) {
        badRows[0].scrollIntoView({ behavior: "smooth", block: "center" });
      }
    }
  });

  // Модальное окно передачи техники
  const modal = document.getElementById("redeploy-modal");
  const modalVehId = document.getElementById("redeploy_vehicle_id");
  const modalTitle = document.getElementById("redeploy-modal-title");
  document.querySelectorAll("[data-redeploy-btn]").forEach((btn) => {
    btn.addEventListener("click", () => {
      if (btn.disabled || !modal) return;
      if (modalVehId) modalVehId.value = btn.getAttribute("data-redeploy-btn");
      if (modalTitle) modalTitle.textContent = `Передача техники: ${btn.getAttribute("data-veh-label")}`;
      modal.classList.add("open");
    });
  });
  document.querySelectorAll("[data-close-modal]").forEach((btn) => {
    btn.addEventListener("click", () => {
      if (modal) modal.classList.remove("open");
    });
  });

  // Переключение блока «Из них в боевом расчёте» для Word
  const combatRolesToggle = document.getElementById("use-combat-roles-toggle");
  const combatRolesBox = document.getElementById("combat-roles-box");
  if (combatRolesToggle && combatRolesBox) {
    combatRolesToggle.addEventListener("change", () => {
      combatRolesBox.classList.toggle("hidden", !combatRolesToggle.checked);
    });
  }

  recalcAll();
})();
