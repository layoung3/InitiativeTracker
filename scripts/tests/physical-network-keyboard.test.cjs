const test = require("node:test");
const assert = require("node:assert/strict");
const { keys, edit } = require("../../InitiativeTracker.Web/wwwroot/js/physical-network-keyboard.js");

test("touch keyboard supplies every printable ASCII character", () => {
    const all = new Set([...keys("lower"), ...keys("upper"), ...keys("symbols"), " "]);
    assert.equal(all.size, 95);
    for (let i = 32; i <= 126; i++) assert.ok(all.has(String.fromCharCode(i)));
});
test("touch editing respects selection and field limits", () => {
    assert.deepEqual(edit("abcd", 1, 3, "!", 4), { value: "a!d", cursor: 2 });
    assert.deepEqual(edit("abcd", 4, 4, "!", 4), { value: "abcd", cursor: 4 });
    assert.deepEqual(edit("abcd", 4, 4, "Space", 5), { value: "abcd ", cursor: 5 });
});
test("backspace and clear are local and never submit", () => {
    assert.deepEqual(edit("a😀", 3, 3, "Backspace", 32), { value: "a", cursor: 1 });
    assert.deepEqual(edit("abcd", 1, 3, "Backspace", 32), { value: "ad", cursor: 1 });
    assert.deepEqual(edit("abcd", 4, 4, "Clear", 32), { value: "", cursor: 0 });
    assert.deepEqual(edit("a", 1, 1, "Enter", 32), { value: "a", cursor: 1 });
});
