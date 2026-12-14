// 后台格式化输出探测触发（fire-and-forget）——main 侧专用（require('http') 不能进渲染进程）
// 契约：docs/superpowers/plans/2026-12-14-save-not-gated-by-probe.md Task 7
// 保存先行：设置页保存后只触发不等待；探测端点不可达/超时都不得让渲染层炸，故永不 reject。
const http = require('http');

/**
 * POST http://127.0.0.1:<port>/api/probe-response-format-bg（body 空 {}，结果忽略）
 * @param {number|string} port NIU_API_PORT
 * @param {{timeoutMs?: number}} [opts] socket 空闲超时，默认 5000ms
 * @returns {Promise<{ok: boolean, status?: number, reason?: string}>} 摘要；永不 reject
 */
function triggerBackgroundProbe(port, { timeoutMs = 5000 } = {}) {
  return new Promise((resolve) => {
    try {
      const req = http.request({
        hostname: '127.0.0.1',
        port: parseInt(port, 10),
        path: '/api/probe-response-format-bg',
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'Content-Length': 2 },
        timeout: timeoutMs
      });
      req.on('error', (e) => { resolve({ ok: false, reason: e.message }); });  // 后端不可达——忽略
      req.on('timeout', () => { req.destroy(); resolve({ ok: false, reason: `HTTP 超时（${timeoutMs}ms）` }); });
      req.on('response', (res) => {
        res.resume();  // 响应体丢弃（结果忽略）
        res.on('end', () => { resolve({ ok: true, status: res.statusCode }); });
      });
      req.write('{}');
      req.end();
    } catch (e) {
      resolve({ ok: false, reason: String(e) });
    }
  });
}

module.exports = { triggerBackgroundProbe };
