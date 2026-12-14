// main 侧后台探测触发（lib/probe-trigger.js）定向测试——node:test 原生 API，断言 node:assert/strict
// 契约：docs/superpowers/plans/2026-12-14-save-not-gated-by-probe.md Task 7
// 关键不变量：保存不被探测阻断——触发方绝不等待响应体；探测端点不可达只 resolve 不 reject。
const { test, describe } = require('node:test');
const assert = require('node:assert/strict');
const http = require('node:http');

const { triggerBackgroundProbe } = require('../ui/main/lib/probe-trigger.js');

function listen(server) {
  return new Promise((resolve) => server.listen(0, '127.0.0.1', () => resolve(server.address().port)));
}

function shutdown(server) {
  if (server.closeAllConnections) server.closeAllConnections();
  return new Promise((resolve) => server.close(resolve));
}

const delay = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

describe('triggerBackgroundProbe', () => {
  test('①POST 到 bg 端点（空 body {}）且不等待响应体', async () => {
    let seen = null;
    const server = http.createServer((req, res) => {
      let body = '';
      req.on('data', (chunk) => { body += chunk; });
      req.on('end', () => { seen = { method: req.method, url: req.url, body }; });
      // 故意 1500ms 后才回响应——触发方不得等它（应在 timeoutMs 附近就 settle）
      setTimeout(() => {
        res.writeHead(200, { 'Content-Type': 'application/json' });
        res.end('{"triggered":true}');
      }, 1500);
    });
    const port = await listen(server);
    try {
      const startedAt = Date.now();
      const p = triggerBackgroundProbe(port, { timeoutMs: 300 });
      assert.equal(typeof p.then, 'function', '必须返回 Promise');

      for (let i = 0; i < 20 && !seen; i++) await delay(50);
      assert.ok(seen, '假服务未收到请求（fire-and-forget 应已在途）');
      assert.equal(seen.method, 'POST');
      assert.equal(seen.url, '/api/probe-response-format-bg');
      assert.deepEqual(JSON.parse(seen.body || '{}'), {}, 'body 应为空对象');

      const result = await p;
      const elapsed = Date.now() - startedAt;
      assert.ok(elapsed < 1000, `不该等待响应体：应在 timeoutMs(300) 附近 settle，实测 ${elapsed}ms`);
      assert.equal(result.ok, false, '超时 → 摘要标记失败（仍 resolve）');
    } finally {
      await shutdown(server);
    }
  });

  test('②后端不可达 → resolve 而不 reject（不让渲染层炸）', async () => {
    const server = http.createServer(() => {});
    const port = await listen(server);
    await shutdown(server);  // 立刻关掉 → 该端口 connection refused

    // 若实现 reject，这一行就抛使测试红
    const result = await triggerBackgroundProbe(port);
    assert.ok(result && result.ok === false, `应返回失败摘要，实得 ${JSON.stringify(result)}`);
  });

  test('③响应头已发但 body 提前 FIN → 不永久 pending（resolve ok:false）', async () => {
    const server = http.createServer((req, res) => {
      // 后端崩溃/代理断开形态：头已发、Content-Length 永不满足，50ms 后 FIN 关闭
      res.writeHead(200, { 'Content-Type': 'application/json', 'Content-Length': 100 });
      res.flushHeaders();
      setTimeout(() => res.destroy(), 50);
    });
    const port = await listen(server);
    try {
      const startedAt = Date.now();
      const p = triggerBackgroundProbe(port, { timeoutMs: 1500 });
      // 只等 res.on('end') 的实现永不 settle → race 兜住，断言而不是让测试挂死
      const outcome = await Promise.race([
        p.then((r) => ({ settled: true, r })),
        delay(2000).then(() => ({ settled: false }))
      ]);
      const elapsed = Date.now() - startedAt;
      assert.ok(outcome.settled, `promise 永久 pending（${elapsed}ms 仍未 settle）`);
      // 50ms 就 FIN——靠 close 快路径秒回；若只靠硬截止(1500ms)兜，此断言红
      assert.ok(elapsed < 500, `响应提前关闭应秒 settle，实测 ${elapsed}ms`);
      assert.equal(outcome.r.ok, false, `应返回失败摘要，实得 ${JSON.stringify(outcome.r)}`);
    } finally {
      await shutdown(server);
    }
  });

  test('④慢速滴流（socket 永不空闲）→ 硬截止仍按 timeoutMs settle', async () => {
    const server = http.createServer((req, res) => {
      res.writeHead(200, { 'Content-Type': 'application/json' });  // 无 Content-Length → chunked
      res.flushHeaders();
      const iv = setInterval(() => res.write('x'), 100);  // 每 100ms 滴一点：socket 空闲超时永不触发
      res.on('close', () => clearInterval(iv));
    });
    const port = await listen(server);
    try {
      const startedAt = Date.now();
      const p = triggerBackgroundProbe(port, { timeoutMs: 300 });
      const outcome = await Promise.race([
        p.then((r) => ({ settled: true, r })),
        delay(2000).then(() => ({ settled: false }))
      ]);
      const elapsed = Date.now() - startedAt;
      assert.ok(outcome.settled, `滴流下永不 settle（缺硬截止）：${elapsed}ms`);
      assert.ok(elapsed >= 250 && elapsed < 900, `应在硬截止(300ms) 附近 settle，实测 ${elapsed}ms`);
      assert.equal(outcome.r.ok, false, `应返回失败摘要，实得 ${JSON.stringify(outcome.r)}`);
    } finally {
      await shutdown(server);
    }
  });
});
