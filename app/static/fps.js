/* Интерактивность страницы «Привлечение в ФПС» без внешних библиотек */

(function () {
  if (window.bindPsoPschFilter) {
    window.bindPsoPschFilter(
      document.getElementById("fps-filter-pso"),
      document.getElementById("fps-filter-psch")
    );
  }

  // Переключение вкладок Журнал / Сводка
  const tabBtns = document.querySelectorAll("[data-fps-tab]");
  const journalTab = document.getElementById("fps-tab-journal");
  const summaryTab = document.getElementById("fps-tab-summary");
  tabBtns.forEach((btn) => {
    btn.addEventListener("click", () => {
      const target = btn.getAttribute("data-fps-tab");
      tabBtns.forEach((b) => b.classList.toggle("active", b === btn));
      if (journalTab) journalTab.classList.toggle("hidden", target !== "journal");
      if (summaryTab) summaryTab.classList.toggle("hidden", target !== "summary");
    });
  });

  // Быстрый выбор периода: Сегодня / Месяц / Год + автоотправка фильтров
  const filterForm = document.getElementById("fps-filter-form");
  if (filterForm) {
    filterForm.querySelectorAll(".js-auto-submit").forEach((el) => {
      el.addEventListener("change", () => filterForm.submit());
    });
  }
  document.querySelectorAll("[data-fps-range]").forEach((btn) => {
    btn.addEventListener("click", () => {
      if (!filterForm) return;
      const fromInp = filterForm.querySelector('[name="date_from"]');
      const toInp = filterForm.querySelector('[name="date_to"]');
      if (!fromInp || !toInp) return;
      const maxIso = toInp.getAttribute("max") || toInp.value;
      const [y, m] = maxIso.split("-").map((x) => parseInt(x, 10));
      const pad = (n) => String(n).padStart(2, "0");
      let startStr = maxIso;
      const mode = btn.getAttribute("data-fps-range");
      if (mode === "month") {
        startStr = `${y}-${pad(m)}-01`;
      } else if (mode === "year") {
        startStr = `${y}-01-01`;
      }
      fromInp.value = startStr;
      toInp.value = maxIso;
      filterForm.submit();
    });
  });

  // Фильтруемый комбобокс «Подразделение ФПС» (можно печатать руками)
  const extDataEl = document.getElementById("fps-ext-options");
  let extList = [];
  if (extDataEl) {
    try { extList = JSON.parse(extDataEl.textContent || "[]"); } catch { extList = []; }
  }
  document.querySelectorAll(".js-fps-combo").forEach((wrap) => {
    const inp = wrap.querySelector(".js-fps-combo-input");
    const idHid = wrap.querySelector(".js-fps-combo-id");
    const otherHid = wrap.querySelector(".js-fps-combo-other");
    const menu = wrap.querySelector(".js-fps-combo-menu");
    if (!inp || !idHid || !otherHid || !menu) return;

    function syncHiddenFromText() {
      const val = inp.value.trim();
      const low = val.toLowerCase();
      const exact = extList.find((e) => e.name.toLowerCase() === low || (e.code && e.code.toLowerCase() === low));
      if (exact) {
        idHid.value = String(exact.id);
        otherHid.value = "";
      } else if (val) {
        idHid.value = "other";
        otherHid.value = val;
      } else {
        idHid.value = "";
        otherHid.value = "";
      }
    }

    function renderMenu() {
      const q = inp.value.trim().toLowerCase();
      const filtered = q
        ? extList.filter((e) => e.name.toLowerCase().includes(q) || (e.district && e.district.toLowerCase().includes(q)))
        : extList;
      menu.innerHTML = "";
      const shown = filtered.slice(0, 40);
      shown.forEach((e) => {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "fps-combo-item";
        btn.textContent = e.district ? `${e.name} (${e.district})` : e.name;
        btn.addEventListener("mousedown", (ev) => {
          ev.preventDefault();
          inp.value = e.name;
          idHid.value = String(e.id);
          otherHid.value = "";
          menu.classList.add("hidden");
        });
        menu.appendChild(btn);
      });
      if (!shown.length && q) {
        const hint = document.createElement("div");
        hint.className = "fps-combo-hint";
        hint.textContent = `Будет сохранено как «${inp.value.trim()}»`;
        menu.appendChild(hint);
      }
      menu.classList.remove("hidden");
    }

    inp.addEventListener("focus", renderMenu);
    inp.addEventListener("input", () => { syncHiddenFromText(); renderMenu(); });
    inp.addEventListener("blur", () => {
      syncHiddenFromText();
      setTimeout(() => menu.classList.add("hidden"), 120);
    });
    const parentForm = inp.closest("form");
    if (parentForm) parentForm.addEventListener("submit", syncHiddenFromText);
  });

  // Строгий выбор части ФПС с переключением поля «Другая…» (инлайн-редактирование)
  function syncExternalOther(selectEl) {
    const wrap = selectEl.closest(".field-group, .js-fps-ext-wrap");
    if (!wrap) return;
    const otherInput = wrap.querySelector(".js-fps-ext-other");
    if (!otherInput) return;
    const isOther = selectEl.value === "other";
    otherInput.classList.toggle("hidden", !isOther);
    otherInput.required = isOther;
    if (!isOther) {
      otherInput.value = "";
    }
  }
  document.querySelectorAll(".js-fps-ext-select").forEach((sel) => {
    syncExternalOther(sel);
    sel.addEventListener("change", () => syncExternalOther(sel));
  });

  // Инлайн-редактирование записи прямо в таблице
  document.querySelectorAll("[data-fps-edit-row]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const id = btn.getAttribute("data-fps-edit-row");
      document.querySelectorAll(`.fps-view-${id}`).forEach((el) => el.classList.add("hidden"));
      document.querySelectorAll(`.fps-edit-${id}`).forEach((el) => el.classList.remove("hidden"));
      if (btn.getAttribute("data-focus-end") === "1") {
        const endInp = document.querySelector(`[data-fps-end-input="${id}"]`);
        if (endInp) endInp.focus();
      }
    });
  });

  document.querySelectorAll("[data-fps-cancel-row]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const id = btn.getAttribute("data-fps-cancel-row");
      document.querySelectorAll(`.fps-edit-${id}`).forEach((el) => el.classList.add("hidden"));
      document.querySelectorAll(`.fps-view-${id}`).forEach((el) => el.classList.remove("hidden"));
    });
  });
})();
