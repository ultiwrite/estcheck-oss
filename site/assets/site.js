// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 DWS Offshore Fund
// EstCheck UI interactions: responsive mobile drawer, code tabs, clipboard copy.

(function () {
  "use strict";

  document.addEventListener("DOMContentLoaded", () => {
    // Mobile navigation drawer
    const menuBtn = document.querySelector("[data-menu-toggle]");
    const drawer = document.querySelector("[data-mobile-drawer]");
    if (menuBtn && drawer) {
      menuBtn.addEventListener("click", () => {
        const open = drawer.classList.toggle("open");
        menuBtn.setAttribute("aria-expanded", open ? "true" : "false");
        menuBtn.textContent = open ? "Close" : "Menu";
      });
    }

    // Tabbed code blocks
    document.querySelectorAll("[data-codebox]").forEach((box) => {
      const tabs = box.querySelectorAll("[data-tab]");
      const panes = box.querySelectorAll("[data-pane]");
      tabs.forEach((tab) => {
        tab.addEventListener("click", () => {
          const target = tab.getAttribute("data-tab");
          tabs.forEach((t) => {
            const active = t === tab;
            t.classList.toggle("active", active);
            t.setAttribute("aria-selected", active ? "true" : "false");
          });
          panes.forEach((p) => {
            p.classList.toggle("active", p.getAttribute("data-pane") === target);
          });
        });
      });

      const copyBtn = box.querySelector("[data-copy-active]");
      if (copyBtn) {
        copyBtn.addEventListener("click", async () => {
          const activePane = box.querySelector("[data-pane].active");
          if (!activePane) return;
          const code = activePane.querySelector("code");
          const text = code ? code.textContent : activePane.textContent;
          try {
            await navigator.clipboard.writeText(text.trim());
            copyBtn.textContent = "Copied";
            setTimeout(() => {
              copyBtn.textContent = "Copy";
            }, 1600);
          } catch (_) {
            copyBtn.textContent = "Select & Copy";
          }
        });
      }
    });

    // Standalone copy buttons
    document.querySelectorAll("[data-copy-text]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const text = btn.getAttribute("data-copy-text") || "";
        const orig = btn.textContent;
        try {
          await navigator.clipboard.writeText(text);
          btn.textContent = "Copied";
          setTimeout(() => {
            btn.textContent = orig;
          }, 1600);
        } catch (_) {
          btn.textContent = "Select & Copy";
        }
      });
    });
  });
})();
