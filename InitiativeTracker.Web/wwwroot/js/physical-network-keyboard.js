/* Local form keyboard. No credential persistence, logging, or network calls. */
(function () {
    "use strict";
    const letters = "qwertyuiopasdfghjklzxcvbnm";
    const symbols = Array.from({ length: 94 }, (_, i) => String.fromCharCode(i + 33))
        .filter(ch => !/[A-Za-z]/.test(ch)).join("");

    function keys(mode) {
        return Array.from(mode === "symbols" ? symbols : mode === "upper" ? letters.toUpperCase() : letters);
    }

    function edit(value, start, end, key, limit) {
        start = Math.max(0, Math.min(value.length, start));
        end = Math.max(start, Math.min(value.length, end));
        if (key === "Clear") return { value: "", cursor: 0 };
        if (key === "Backspace") {
            if (start === end && start > 0) {
                const previous = Array.from(value.slice(0, start)).pop();
                start -= previous.length;
            }
            return { value: value.slice(0, start) + value.slice(end), cursor: start };
        }
        const replacement = key === "Space" ? " " : key;
        if (!/^[\x20-\x7e]$/.test(replacement)) return { value, cursor: end };
        const next = value.slice(0, start) + replacement + value.slice(end);
        if (next.length > limit) return { value, cursor: end };
        return { value: next, cursor: start + replacement.length };
    }

    function attach(form) {
        const panel = form.querySelector("[data-touch-keyboard]");
        const fields = Array.from(form.querySelectorAll("input[data-touch-field]"));
        if (!panel || fields.length === 0) return;
        let target = fields[0], mode = "lower";
        const status = document.createElement("p");
        status.className = "small mb-2";
        const grid = document.createElement("div");
        grid.className = "d-flex flex-wrap gap-1";
        panel.append(status, grid);

        function choose(field) {
            target = field;
            status.textContent = target.type === "password" ? "Editing password (masked)" : "Editing Wi-Fi name";
        }
        function render() {
            grid.replaceChildren();
            for (const key of [...keys(mode), "Space", "Backspace", "Clear", "ABC", "abc", "123"]) {
                const button = document.createElement("button");
                button.type = "button";
                button.className = "btn btn-outline-secondary";
                button.style.minHeight = "44px";
                button.style.minWidth = "44px";
                button.textContent = key;
                // Preserve the selected text/caret when tapping a keyboard key.
                button.addEventListener("pointerdown", event => event.preventDefault());
                button.addEventListener("click", () => {
                    if (["ABC", "abc", "123"].includes(key)) {
                        mode = key === "ABC" ? "upper" : key === "123" ? "symbols" : "lower";
                        render();
                        return;
                    }
                    const result = edit(target.value, target.selectionStart ?? target.value.length,
                        target.selectionEnd ?? target.value.length, key, target.maxLength);
                    target.value = result.value;
                    target.focus({ preventScroll: true });
                    target.setSelectionRange(result.cursor, result.cursor);
                    target.dispatchEvent(new Event("input", { bubbles: true }));
                });
                grid.appendChild(button);
            }
        }
        for (const field of fields) field.addEventListener("focus", () => choose(field));
        form.addEventListener("submit", () => {
            for (const button of form.querySelectorAll("button")) button.disabled = true;
        });
        // Never restore a password from a back/forward cached form.
        window.addEventListener("pageshow", event => {
            if (!event.persisted) return;
            for (const field of fields) if (field.type === "password") field.value = "";
            for (const button of form.querySelectorAll("button")) button.disabled = false;
        });
        choose(target);
        render();
        panel.hidden = false;
    }

    if (typeof module === "object" && module.exports) module.exports = { keys, edit };
    if (typeof document !== "undefined") {
        const initialize = () => document.querySelectorAll("form[data-network-credentials]").forEach(attach);
        if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", initialize, { once: true });
        else initialize();
    }
}());
