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
});
