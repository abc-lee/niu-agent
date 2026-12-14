// 设置页接入「保存先行、探测后台」结构断言——node:test 原生 API
// 契约：docs/superpowers/plans/2026-12-14-save-not-gated-by-probe.md Task 6
// 受测对象是渲染进程源码本身（无 DOM 环境，只做源码级不变量断言）：
//   1) 测试通过后不得再有「探测失败即 return」的闸门，也不得由前端拼装探测 payload；
//   2) 保存入口必须走 window.SaveFlow.runSaveFlow，且 savePayload 用 save-config IPC 四键契约。
const { test, describe } = require('node:test');
const assert = require('node:assert/strict');
const { readFileSync } = require('node:fs');
const { join } = require('node:path');

const SETTINGS_HTML = join(__dirname, '..', 'ui', 'main', 'windows', 'settings', 'index.html');

function read(path) {
  return readFileSync(path, 'utf8');
}

describe('settings/index.html：保存不被探测阻断', () => {

  test('源码里不再有探测门槛', () => {
    const src = read(SETTINGS_HTML);
    assert.ok(!/result\s*!==\s*'supported'/.test(src), '不得保留「探测结果 !== supported 即 return」的闸门');
    assert.ok(!src.includes('probeResponseFormat'), '不得再由前端调用 probeResponseFormat 探测');
  });

  test('testAndSave 走 window.SaveFlow.runSaveFlow', () => {
    const src = read(SETTINGS_HTML);
    assert.ok(src.includes('runSaveFlow'), 'testAndSave 必须调用 SaveFlow.runSaveFlow');
    assert.ok(src.includes('save-flow.js'), '必须 <script> 引入 lib/save-flow.js');
    assert.ok(src.includes('triggerBackgroundProbe'), '必须把 triggerBackgroundProbe 作为依赖注入');
  });

  test('savePayload 使用 IPC 契约四键', () => {
    const src = read(SETTINGS_HTML);
    for (const k of ['configName', 'formValues', 'probeResults', 'loadedNamedEntry']) {
      assert.ok(src.includes(k), `savePayload 缺少契约键 ${k}`);
    }
    // 保存先行：前端不得再产出探测档位（probeResults 恒 null）
    assert.ok(/probeResults:\s*null/.test(src), 'probeResults 必须是字面量 null');
  });
});
