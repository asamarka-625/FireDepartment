(() => {
  const form = document.getElementById("psch-form");
  const status = document.getElementById("draft-status");
  const banner = document.getElementById("draft-banner");
  const dirtyBadge = document.getElementById("dirty-indicator");
  const clearBtns = document.querySelectorAll(".js-clear-draft");
  if (!form || !status) return;

  const storageKey = `sz_psch_draft:${form.dataset.user || ""}:${form.dataset.unit || ""}:${form.dataset.dutyIso || ""}`;
  const value = (el) => (el.type === "checkbox" ? String(el.checked) : el.value);
  const fields = [...form.elements].filter(
    (el) =>
      el.name &&
      !el.readOnly &&
      !el.disabled &&
      ["text", "number", "time", "date", "checkbox", "select-one", "textarea"].includes(el.type)
  );
  const baseline = new Map(fields.map((el) => [el.name, value(el)]));
  const draftEl = document.getElementById("draft-data");
  const serverDraft = draftEl ? JSON.parse(draftEl.textContent || "{}") : {};
  const unresolved = {};
  const notices = [];
  const hasServerDraft = Object.keys(serverDraft).length > 0;

  function loadLocalDraft() {
    try {
      const raw = sessionStorage.getItem(storageKey);
      return raw ? JSON.parse(raw) : {};
    } catch {
      return {};
    }
  }

  function clearLocalDraft() {
    try {
      sessionStorage.removeItem(storageKey);
    } catch {}
  }

  function saveLocalDraft() {
    const changes = {};
    for (const [k, pair] of Object.entries(unresolved)) {
      changes[k] = pair;
    }
    for (const el of fields) {
      if (value(el) !== baseline.get(el.name)) {
        changes[el.name] = [baseline.get(el.name), value(el)];
      }
    }
    try {
      if (Object.keys(changes).length === 0) {
        sessionStorage.removeItem(storageKey);
      } else {
        sessionStorage.setItem(storageKey, JSON.stringify(changes));
      }
    } catch {}
  }

  // Если страница открыта после успешного сохранения (?ok=1), очищаем локальный черновик
  const urlParams = new URLSearchParams(window.location.search);
  if (urlParams.get("ok") === "1") {
    clearLocalDraft();
  }

  const localDraft = hasServerDraft ? {} : loadLocalDraft();
  const hasLocalSavedDraft = Object.keys(localDraft).length > 0;
  const activeDraft = hasServerDraft ? serverDraft : localDraft;

  const vehFieldLabels = {
    status: "Статус",
    dispatch_order: "Ход",
    crew_leader: "Старший",
    crew_count: "Л/С",
    gdzs_count: "ГДЗС",
    vp_source_vehicle_id: "Источник ВП",
    comment_reason: "Причина",
    comment_date: "Дата",
    repair_expected_end_date: "План окончания ремонта",
    sizod_air_count: "СИЗОД возд. (расч.)",
    sizod_air_reserve_count: "СИЗОД возд. (рез.)",
    sizod_oxygen_count: "СИЗОД кисл. (расч.)",
    sizod_oxygen_reserve_count: "СИЗОД кисл. (рез.)",
    gasi_count: "ГАСИ",
    motopump_count: "Мотопомпа",
    suit_l1_count: "Л-1",
    suit_task_count: "ТАСК",
    suit_tok_count: "ТОК",
    suit_hydro_count: "Гидрокостюмы",
    foam_liters: "ПО (л)",
  };

  function fieldLabel(name, el) {
    const m = /^v_(\d+)_(.+)$/.exec(name);
    if (m) {
      const row = document.getElementById(`veh-row-${m[1]}`);
      const veh = row ? row.getAttribute("data-label") || `Машина #${m[1]}` : `Машина #${m[1]}`;
      return `${veh} — ${vehFieldLabels[m[2]] || m[2]}`;
    }
    const lbl = el && el.closest ? el.closest(".field-group, label")?.querySelector(".field-label, span") : null;
    return lbl ? lbl.textContent.trim() : name;
  }

  function notify(message) {
    if (banner) banner.classList.remove("hidden");
    status.textContent = message;
  }

  function hasLocalDirty() {
    return fields.some((el) => value(el) !== baseline.get(el.name));
  }

  function syncDirtyUi() {
    const dirty = hasLocalDirty() || Object.keys(unresolved).length > 0;
    if (dirtyBadge) dirtyBadge.classList.toggle("hidden", !dirty);
    clearBtns.forEach((btn) =>
      btn.classList.toggle("hidden", !(dirty || hasServerDraft || hasLocalSavedDraft))
    );
    saveLocalDraft();
  }

  window.__stroyevayaHasDirty = () => {
    if (window.__stroyevayaAllowLeave) return false;
    return hasLocalDirty() || Object.keys(unresolved).length > 0;
  };

  for (const [name, pair] of Object.entries(activeDraft)) {
    if (!Array.isArray(pair) || pair.length !== 2) continue;
    const [oldValue, newValue] = pair;
    const el = form.elements.namedItem(name);
    if (!el || !baseline.has(name) || value(el) !== oldValue) {
      unresolved[name] = [oldValue, newValue];
      notices.push(`${fieldLabel(name, el)} (ваш ввод: ${newValue})`);
      continue;
    }
    if (el.type === "checkbox") el.checked = newValue === "true";
    else el.value = newValue;
    const det = el.closest ? el.closest("details") : null;
    if (det) det.open = true;
    const stMatch = /^v_(\d+)_status$/.exec(name);
    if (stMatch) {
      const vpWrap = document.getElementById(`vp_wrap_${stMatch[1]}`);
      if (vpWrap) vpWrap.classList.toggle("hidden", el.value !== "ВП");
    }
    el.dispatchEvent(new Event("input", { bubbles: true }));
    if (el.type === "checkbox") el.dispatchEvent(new Event("change", { bubbles: true }));
  }

  if (hasServerDraft || hasLocalSavedDraft) {
    const srcTxt = hasServerDraft
      ? "Восстановлен личный черновик."
      : "Восстановлены несохранённые правки из текущей сессии браузера.";
    notify(
      srcTxt +
        " Для подачи проверьте значения." +
        (notices.length ? " Требуют сверки: " + notices.join("; ") : "")
    );
  }
  syncDirtyUi();

  form.addEventListener("input", syncDirtyUi);
  form.addEventListener("change", syncDirtyUi);
  form.addEventListener("submit", (ev) => {
    if (!ev.defaultPrevented) {
      window.__stroyevayaAllowLeave = true;
    }
  });
  window.addEventListener("beforeunload", (ev) => {
    if (window.__stroyevayaHasDirty && window.__stroyevayaHasDirty()) {
      ev.preventDefault();
      ev.returnValue = "";
    }
  });

  clearBtns.forEach((btn) => {
    btn.addEventListener("click", async () => {
      if (!window.confirm("Сбросить черновик и вернуться к сохранённым данным в базе?")) {
        return;
      }
      try {
        const res = await fetch(
          `/psch/${form.dataset.unit}/draft/clear?duty_date=${form.dataset.dutyIso}`,
          {
            method: "POST",
            headers: { "X-CSRF-Token": form.elements.csrf_token.value },
          }
        );
        if (!res.ok) throw new Error();
        clearLocalDraft();
        window.__stroyevayaAllowLeave = true;
        window.location = `/psch/${form.dataset.unit}?date=${form.dataset.dutyIso}`;
      } catch {
        notify("Не удалось сбросить черновик. Попробуйте обновить страницу.");
      }
    });
  });

  document.querySelectorAll('#redeploy-modal form, form[id^="return-form-"]').forEach((operation) => {
    operation.addEventListener("submit", async (event) => {
      event.preventDefault();
      if (typeof operation.reportValidity === "function" && !operation.reportValidity()) {
        return;
      }
      const redeployVidEl = operation.querySelector("#redeploy_vehicle_id");
      const skipPrefix = redeployVidEl && redeployVidEl.value ? `v_${redeployVidEl.value}_` : "";
      const changes = {};
      for (const [k, pair] of Object.entries(unresolved)) {
        if (!skipPrefix || !k.startsWith(skipPrefix)) changes[k] = pair;
      }
      for (const el of fields) {
        if (skipPrefix && el.name.startsWith(skipPrefix)) continue;
        if (value(el) !== baseline.get(el.name)) changes[el.name] = [baseline.get(el.name), value(el)];
      }
      try {
        const response = await fetch(
          `/psch/${form.dataset.unit}/draft?duty_date=${form.dataset.dutyIso}`,
          {
            method: "POST",
            headers: {
              "Content-Type": "application/json",
              "X-CSRF-Token": form.elements.csrf_token.value,
            },
            body: JSON.stringify(changes),
          }
        );
        if (!response.ok) throw new Error();
        clearLocalDraft();
        window.__stroyevayaAllowLeave = true;
        HTMLFormElement.prototype.submit.call(operation);
      } catch {
        notify("Не удалось сохранить черновик. Ввод остался на экране, операция отменена.");
        document.getElementById("redeploy-modal")?.classList.remove("open");
        if (banner) banner.scrollIntoView();
        else status.scrollIntoView();
      }
    });
  });
})();
