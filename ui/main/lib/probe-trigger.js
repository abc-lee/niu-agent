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
    let req;
    // 单次生效 + 全路径清定时器：error/timeout/硬截止/响应结束/提前关闭 谁先到都算
    let done = false;
    const finish = (summary) => {
      if (done) return;
      done = true;
      clearTimeout(timer);
      resolve(summary);
    };
    // 硬截止（自发起计）——`timeout` 只是 socket 空闲超时，慢速滴流的响应可以远超它
    const timer = setTimeout(() => {
      if (req) req.destroy();
      finish({ ok: false, reason: `HTTP 超时（${timeoutMs}ms）` });
    }, timeoutMs);
    timer.unref();  // 触发即忘：不得把 main 进程/测试事件循环钉住
    try {
      req = http.request({
        hostname: '127.0.0.1',
        port: parseInt(port, 10),
        path: '/api/probe-response-format-bg',
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'Content-Length': 2 },
        timeout: timeoutMs
      });
      req.on('error', (e) => { finish({ ok: false, reason: e.message }); });  // 后端不可达——忽略
      req.on('timeout', () => { req.destroy(); finish({ ok: false, reason: `HTTP 超时（${timeoutMs}ms）` }); });
      req.on('response', (res) => {
        res.resume();  // 响应体丢弃（结果忽略）
        // 只看 end 不够：后端崩溃/代理断开时 res 只发 close（aborted），永不 end
        res.on('close', () => {
          finish(res.complete
            ? { ok: true, status: res.statusCode }
            : { ok: false, reason: '响应提前关闭' });
        });
      });
      req.write('{}');
      req.end();
    } catch (e) {
      finish({ ok: false, reason: String(e) });
    }
  });
}

module.exports = { triggerBackgroundProbe };
