"use strict";
/* tests/test_html_score_parity.py 的 JS 端：直接執行 docs/cow-charts.html 裡的 <script> 原碼，
   不另抄評分。用法：node html_parity_runner.js <html 路徑> < cases.json > results.json
   頁面最後的 DOM 綁定段在 Node 沒有 DOM 可用 → querySelector 丟 NO_DOM 停在那裡；
   函式宣告與前段常數此時都已就緒。其他例外一律往外丟，不吞。 */
var fs = require("fs"), vm = require("vm");
var html = fs.readFileSync(process.argv[2], "utf8");
var blocks = html.match(/<script>[\s\S]*?<\/script>/g) || [];
if (blocks.length !== 1) throw new Error("預期 1 個 <script>，實得 " + blocks.length);
var src = blocks[0].slice("<script>".length, -"</script>".length);
var NO_DOM = "NO_DOM";
var sandbox = { document: { querySelector: function () { throw NO_DOM; } } };
vm.createContext(sandbox);
try { vm.runInContext(src, sandbox, { filename: "cow-charts.html" }); }
catch (e) { if (e !== NO_DOM) throw e; }
["indicators", "twHigh", "cryptoPanels", "trendScore", "panelMeta", "divergenceCombo", "rescale"].forEach(function (n) {
  if (typeof sandbox[n] !== "function") throw new Error("HTML 找不到函式 " + n);
});

function panel(p) {
  return { score: p.score, level: p.level, naMax: sandbox.naMax(p),
    dims: p.dims.map(function (d) { return { name: d.name, score: d.score, max: d.max, na: !!d.na }; }) };
}
function run(c) {
  if (c.k === "meta") return sandbox.panelMeta(c.kind, c.score)[0];
  var ind = c.ind || sandbox.indicators(c.bars), out = {};
  if (c.want.indexOf("crypto") >= 0) {
    var p = sandbox.cryptoPanels(ind, c.ext);
    out.esc = panel(p[0]); out.low = panel(p[1]);
  }
  if (c.want.indexOf("tw") >= 0) out.tw = panel(sandbox.twHigh(ind, c.chip, c.asOf));
  if (c.want.indexOf("trend") >= 0) out.trend = sandbox.trendScore(ind);
  if (c.want.indexOf("div") >= 0) {
    out.top = sandbox.divergenceCombo(ind, "top"); out.bottom = sandbox.divergenceCombo(ind, "bottom");
  }
  if (c.want.indexOf("last") >= 0) out.last = ind.last;
  return out;
}
process.stdout.write(JSON.stringify(JSON.parse(fs.readFileSync(0, "utf8")).map(run)));
