/* Personal Expense Tracker — Offline Vanilla JS (CSP-safe, no inline scripts) */
(function () {
  "use strict";

  const csrfToken = document.querySelector('meta[name="csrf-token"]')?.content || "";

  function showToast(message, type = "info") {
    const region = document.getElementById("toast-region");
    if (!region) return;
    const el = document.createElement("div");
    el.className = `toast toast-${type}`;
    const span = document.createElement("span");
    span.textContent = message;
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "toast-close";
    btn.setAttribute("aria-label", "Dismiss");
    btn.textContent = "×";
    btn.addEventListener("click", () => el.remove());
    el.appendChild(span);
    el.appendChild(btn);
    region.appendChild(el);
    window.setTimeout(() => el.remove(), 4200);
  }

  async function apiJson(url, options = {}) {
    const headers = Object.assign(
      { "Content-Type": "application/json", "X-CSRF-Token": csrfToken },
      options.headers || {}
    );
    const resp = await fetch(url, Object.assign({}, options, { headers }));
    let data = {};
    try {
      data = await resp.json();
    } catch (_) {
      data = {};
    }
    if (!resp.ok) {
      throw new Error(data.error || `Request failed (${resp.status})`);
    }
    return data;
  }

  // Auto-dismiss server flashed toasts
  document.querySelectorAll(".toast[data-auto-dismiss]").forEach((toast) => {
    toast.querySelector(".toast-close")?.addEventListener("click", () => toast.remove());
    window.setTimeout(() => toast.remove(), 4500);
  });

  // Safe confirmation handler for delete forms
  document.querySelectorAll("form[data-confirm]").forEach((form) => {
    form.addEventListener("submit", (e) => {
      const msg = form.getAttribute("data-confirm");
      if (msg && !window.confirm(msg)) {
        e.preventDefault();
      }
    });
  });

  /* --------------------------------------------------------------------------
     Quick Entry Bar (Preview -> Confirm -> Save)
     -------------------------------------------------------------------------- */
  const qForm = document.getElementById("quick-entry-form");
  const qInput = document.getElementById("quick-entry-input");
  const qPanel = document.getElementById("quick-preview-panel");
  const qConfirmForm = document.getElementById("qp-confirm-form");
  const qError = document.getElementById("qp-error");
  const qReason = document.getElementById("qp-reason");
  const qWarnings = document.getElementById("qp-warnings");
  const qRaw = document.getElementById("qp-raw-input");
  const qAmount = document.getElementById("qp-amount");
  const qName = document.getElementById("qp-name");
  const qCategory = document.getElementById("qp-category");
  const qAccount = document.getElementById("qp-account");
  const qDate = document.getElementById("qp-date");
  const qSaveBtn = document.getElementById("qp-save-btn");

  function closePreview() {
    if (!qPanel) return;
    qPanel.classList.add("hidden");
    qError?.classList.add("hidden");
    qWarnings?.classList.add("hidden");
  }

  document.getElementById("qp-cancel")?.addEventListener("click", () => {
    closePreview();
    qInput?.focus();
  });
  document.getElementById("qp-cancel-btn")?.addEventListener("click", () => {
    closePreview();
    qInput?.focus();
  });

  if (qForm && qInput && qPanel) {
    qForm.addEventListener("submit", async (e) => {
      e.preventDefault();
      const text = qInput.value.trim();
      if (!text) {
        qInput.focus();
        return;
      }
      qError.classList.add("hidden");
      try {
        const res = await apiJson("/api/quick/preview", {
          method: "POST",
          body: JSON.stringify({ text }),
        });
        const p = res.preview;
        qRaw.value = p.raw_input;
        qAmount.value = p.amount_input;
        qName.value = p.name;
        qCategory.value = String(p.category_id);
        qAccount.value = String(p.account_id);
        qDate.value = p.expense_date;

        if (p.category_reason && p.category_reason !== "default") {
          qReason.textContent = `Auto: ${p.category_reason}`;
          qReason.classList.remove("hidden");
        } else {
          qReason.textContent = "";
          qReason.classList.add("hidden");
        }

        if (p.warnings && p.warnings.length > 0) {
          qWarnings.textContent = p.warnings.join(" ");
          qWarnings.classList.remove("hidden");
        } else {
          qWarnings.classList.add("hidden");
        }

        qPanel.classList.remove("hidden");
        qSaveBtn.focus();
      } catch (err) {
        qError.textContent = err.message;
        qError.classList.remove("hidden");
        showToast(err.message, "error");
      }
    });

    qConfirmForm?.addEventListener("submit", async (e) => {
      e.preventDefault();
      qError.classList.add("hidden");
      qSaveBtn.disabled = true;
      try {
        const res = await apiJson("/api/quick/confirm", {
          method: "POST",
          body: JSON.stringify({
            raw_input: qRaw.value,
            amount: qAmount.value,
            name: qName.value,
            category_id: Number(qCategory.value),
            account_id: Number(qAccount.value),
            expense_date: qDate.value,
          }),
        });
        qInput.value = "";
        closePreview();
        showToast(res.message || "Expense saved.", "success");
        window.setTimeout(() => window.location.reload(), 380);
      } catch (err) {
        qError.textContent = err.message;
        qError.classList.remove("hidden");
      } finally {
        qSaveBtn.disabled = false;
      }
    });
  }

  /* --------------------------------------------------------------------------
     Global Keyboard Shortcuts
     -------------------------------------------------------------------------- */
  document.addEventListener("keydown", (e) => {
    const tag = (document.activeElement?.tagName || "").toLowerCase();
    const isTyping = tag === "input" || tag === "textarea" || tag === "select";

    if (e.key === "Escape") {
      if (qPanel && !qPanel.classList.contains("hidden")) {
        e.preventDefault();
        closePreview();
        qInput?.focus();
      }
      return;
    }

    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
      e.preventDefault();
      qInput?.focus();
      qInput?.select();
      return;
    }

    if (isTyping || e.ctrlKey || e.metaKey || e.altKey) return;

    if (e.key === "/") {
      e.preventDefault();
      qInput?.focus();
    } else if (e.key.toLowerCase() === "n") {
      e.preventDefault();
      window.location.href = "/expenses/new";
    } else if (/^[1-9]$/.test(e.key)) {
      const link = document.querySelector(`.nav-link[data-shortcut="${e.key}"]`);
      if (link && link.getAttribute("href")) {
        window.location.href = link.getAttribute("href");
      }
    }
  });

  /* --------------------------------------------------------------------------
     Financial Theme Switcher (persisted locally in SQLite)
     -------------------------------------------------------------------------- */
  const themeNameLabel = document.getElementById("theme-name-label");
  function getAccentColors() {
    const cs = getComputedStyle(document.documentElement);
    const accent = cs.getPropertyValue("--accent").trim() || "#1f9d74";
    const hover = cs.getPropertyValue("--accent-hover").trim() || "#26b586";
    return { accent, hover };
  }

  function hexToRgba(hex, alpha) {
    const clean = hex.replace("#", "");
    if (clean.length !== 6) return `rgba(31, 157, 116, ${alpha})`;
    const r = parseInt(clean.slice(0, 2), 16);
    const g = parseInt(clean.slice(2, 4), 16);
    const b = parseInt(clean.slice(4, 6), 16);
    return `rgba(${r}, ${g}, ${b}, ${alpha})`;
  }

  document.querySelectorAll("[data-theme-btn]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const chosen = btn.getAttribute("data-theme-btn");
      try {
        const res = await apiJson("/api/theme", {
          method: "POST",
          body: JSON.stringify({ theme: chosen }),
        });
        document.documentElement.setAttribute("data-theme", res.theme);
        document.body.setAttribute("data-theme", res.theme);
        document.querySelectorAll("[data-theme-btn]").forEach((b) => {
          b.classList.toggle("active", b.getAttribute("data-theme-btn") === res.theme);
        });
        if (themeNameLabel) themeNameLabel.textContent = res.meta.name;
        if (typeof window.__reloadDashboardCharts === "function") {
          window.__reloadDashboardCharts();
        }
        showToast(`Theme: ${res.meta.name}`, "success");
      } catch (err) {
        showToast(err.message, "error");
      }
    });
  });

  /* --------------------------------------------------------------------------
     Dashboard Charts (Local Chart.js)
     -------------------------------------------------------------------------- */
  const chartSection = document.querySelector("[data-dashboard-charts]");
  if (chartSection && typeof Chart !== "undefined") {
    const trendCanvas = document.getElementById("trendChart");
    const catCanvas = document.getElementById("categoryChart");
    const trendEmpty = document.getElementById("trendEmpty");
    const catEmpty = document.getElementById("categoryEmpty");

    let trendChart = null;
    let catChart = null;
    let currentDays = 14;

    function formatRupees(val) {
      return "₹" + Number(val || 0).toLocaleString("en-IN", { maximumFractionDigits: 2 });
    }

    async function loadDashboardCharts(days = 14) {
      currentDays = days;
      const { accent, hover } = getAccentColors();
      const financialPalette = [
        accent,
        hover,
        "#4f7cac",
        "#c9963b",
        "#7e8f9e",
        "#558b7e",
        "#9b7e5e",
        "#5a6b7c",
        "#3d7a66",
        "#8b95a5",
      ];
      try {
        const data = await apiJson(`/api/dashboard/charts?days=${days}`, { method: "GET" });

        // Trend Line Chart
        const hasTrendData = data.trend.values.some((v) => v > 0);
        if (trendCanvas) {
          if (!hasTrendData) {
            trendCanvas.classList.add("hidden");
            trendEmpty?.classList.remove("hidden");
          } else {
            trendCanvas.classList.remove("hidden");
            trendEmpty?.classList.add("hidden");

            const ctx = trendCanvas.getContext("2d");
            const grad = ctx.createLinearGradient(0, 0, 0, 240);
            grad.addColorStop(0, hexToRgba(accent, 0.34));
            grad.addColorStop(1, hexToRgba(accent, 0.0));

            if (trendChart) trendChart.destroy();
            trendChart = new Chart(ctx, {
              type: "line",
              data: {
                labels: data.trend.labels,
                datasets: [
                  {
                    label: "Spent",
                    data: data.trend.values,
                    borderColor: hover,
                    backgroundColor: grad,
                    borderWidth: 2,
                    fill: true,
                    tension: 0.32,
                    pointRadius: days > 20 ? 2 : 3.5,
                    pointHoverRadius: 5,
                    pointBackgroundColor: "#0f1317",
                    pointBorderColor: hover,
                    pointBorderWidth: 2,
                  },
                ],
              },
              options: {
                responsive: true,
                maintainAspectRatio: false,
                interaction: { mode: "index", intersect: false },
                plugins: {
                  legend: { display: false },
                  tooltip: {
                    backgroundColor: "#192028",
                    borderColor: "#293340",
                    borderWidth: 1,
                    titleColor: "#eef1f5",
                    bodyColor: hover,
                    padding: 10,
                    callbacks: {
                      label: (c) => ` ${formatRupees(c.parsed.y)}`,
                    },
                  },
                },
                scales: {
                  x: {
                    grid: { display: false },
                    ticks: { color: "#697586", font: { size: 11 }, maxRotation: 0, autoSkipPadding: 14 },
                  },
                  y: {
                    beginAtZero: true,
                    grid: { color: "rgba(41, 51, 64, 0.55)" },
                    border: { display: false },
                    ticks: {
                      color: "#697586",
                      font: { size: 11 },
                      callback: (v) => "₹" + Number(v).toLocaleString("en-IN"),
                    },
                  },
                },
              },
            });
          }
        }

        // Category Doughnut Chart
        if (catCanvas) {
          if (!data.categories.values.length) {
            catCanvas.classList.add("hidden");
            catEmpty?.classList.remove("hidden");
          } else {
            catCanvas.classList.remove("hidden");
            catEmpty?.classList.add("hidden");
            if (catChart) catChart.destroy();
            catChart = new Chart(catCanvas.getContext("2d"), {
              type: "doughnut",
              data: {
                labels: data.categories.labels,
                datasets: [
                  {
                    data: data.categories.values,
                    backgroundColor: data.categories.labels.map(
                      (_, i) => financialPalette[i % financialPalette.length]
                    ),
                    borderColor: "#13181e",
                    borderWidth: 2,
                    hoverOffset: 5,
                  },
                ],
              },
              options: {
                responsive: true,
                maintainAspectRatio: false,
                cutout: "66%",
                plugins: {
                  legend: {
                    position: "bottom",
                    labels: {
                      color: "#9aa5b4",
                      boxWidth: 10,
                      boxHeight: 10,
                      usePointStyle: true,
                      pointStyle: "circle",
                      padding: 12,
                      font: { size: 11 },
                    },
                  },
                  tooltip: {
                    backgroundColor: "#192028",
                    borderColor: "#293340",
                    borderWidth: 1,
                    titleColor: "#eef1f5",
                    bodyColor: "#eef1f5",
                    padding: 10,
                    callbacks: {
                      label: (c) => ` ${c.label}: ${formatRupees(c.parsed)}`,
                    },
                  },
                },
              },
            });
          }
        }
      } catch (err) {
        showToast("Could not load chart data.", "error");
      }
    }

    document.querySelectorAll("[data-trend-days]").forEach((btn) => {
      btn.addEventListener("click", () => {
        document.querySelectorAll("[data-trend-days]").forEach((b) => b.classList.remove("active"));
        btn.classList.add("active");
        loadDashboardCharts(Number(btn.getAttribute("data-trend-days")));
      });
    });

    window.__reloadDashboardCharts = () => loadDashboardCharts(currentDays);
    loadDashboardCharts(14);
  }

  /* --------------------------------------------------------------------------
     Calendar Day Inspector & Day Note Save
     -------------------------------------------------------------------------- */
  const calLayout = document.querySelector(".calendar-layout");
  if (calLayout) {
    const placeholder = document.getElementById("day-panel-placeholder");
    const body = document.getElementById("day-panel-body");
    const dpFriendly = document.getElementById("dp-friendly");
    const dpHeading = document.getElementById("dp-heading");
    const dpTotal = document.getElementById("dp-total");
    const dpExpenses = document.getElementById("dp-expenses");
    const dpAddExpense = document.getElementById("dp-add-expense");
    const dpNoteForm = document.getElementById("dp-note-form");
    const dpNoteInput = document.getElementById("dp-note-input");
    const dpNoteStatus = document.getElementById("dp-note-status");

    let activeDate = "";

    async function openDay(isoDate) {
      activeDate = isoDate;
      document.querySelectorAll(".cal-day").forEach((el) => {
        el.classList.toggle("cal-selected", el.getAttribute("data-cal-date") === isoDate);
      });
      dpNoteStatus.textContent = "";
      try {
        const res = await apiJson(`/api/calendar/day/${isoDate}`, { method: "GET" });
        placeholder?.classList.add("hidden");
        body?.classList.remove("hidden");
        dpFriendly.textContent = res.friendly;
        dpHeading.textContent = res.heading;
        dpTotal.textContent = res.total_display;
        dpAddExpense.href = `/expenses/new?date=${encodeURIComponent(isoDate)}`;
        dpNoteInput.value = res.note || "";
        dpNoteForm.action = `/calendar/day/${isoDate}/note`;

        dpExpenses.innerHTML = "";
        if (!res.expenses.length) {
          const empty = document.createElement("div");
          empty.className = "empty-sub";
          empty.textContent = "No expenses logged on this day.";
          dpExpenses.appendChild(empty);
        } else {
          res.expenses.forEach((item) => {
            const link = document.createElement("a");
            link.href = item.edit_url;
            link.className = "dp-item";

            const left = document.createElement("div");
            const nameEl = document.createElement("div");
            nameEl.className = "dp-item-name";
            nameEl.textContent = item.name;
            const metaEl = document.createElement("div");
            metaEl.className = "dp-item-meta";
            metaEl.textContent = `${item.category_name} · ${item.account_name}`;
            left.appendChild(nameEl);
            left.appendChild(metaEl);

            const amt = document.createElement("div");
            amt.className = "dp-item-amt num";
            amt.textContent = item.amount_display;

            link.appendChild(left);
            link.appendChild(amt);
            dpExpenses.appendChild(link);
          });
        }
      } catch (err) {
        showToast(err.message, "error");
      }
    }

    document.querySelectorAll(".cal-day[data-cal-date]").forEach((btn) => {
      btn.addEventListener("click", () => openDay(btn.getAttribute("data-cal-date")));
    });

    dpNoteForm?.addEventListener("submit", async (e) => {
      e.preventDefault();
      if (!activeDate) return;
      dpNoteStatus.textContent = "Saving…";
      try {
        const res = await apiJson(`/calendar/day/${activeDate}/note`, {
          method: "POST",
          body: JSON.stringify({ content: dpNoteInput.value }),
        });
        dpNoteStatus.textContent = "Saved";
        // Update note indicator dot on calendar cell
        const cell = document.querySelector(`.cal-day[data-cal-date="${activeDate}"] .cal-day-top`);
        if (cell) {
          let dot = cell.querySelector(".cal-note-dot");
          if (res.has_note && !dot) {
            dot = document.createElement("span");
            dot.className = "cal-note-dot";
            dot.title = "Has day note";
            cell.appendChild(dot);
          } else if (!res.has_note && dot) {
            dot.remove();
          }
        }
        showToast("Day note saved.", "success");
      } catch (err) {
        dpNoteStatus.textContent = "Error";
        showToast(err.message, "error");
      }
    });

    const preselected = calLayout.getAttribute("data-selected-day");
    if (preselected) {
      openDay(preselected);
    }
  }
})();
