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
    // 锚定调用点（注释里出现 'runSaveFlow' 不算数）
    assert.ok(/window\.SaveFlow\.runSaveFlow\(/.test(src), 'testAndSave 必须调用 window.SaveFlow.runSaveFlow(...)');
    assert.ok(/script src="[^"]*save-flow\.js"/.test(src), '必须 <script src> 引入 lib/save-flow.js');
    assert.ok(/triggerBackgroundProbe:\s*\(\)\s*=>\s*window\.electronAPI\.triggerBackgroundProbe\(\)/.test(src),
      '必须把 triggerBackgroundProbe 作为依赖注入');
  });

  test('savePayload 使用 IPC 契约四键', () => {
    const src = read(SETTINGS_HTML);
    // 锚定 runSaveFlow 的 input 实参（ConfigMerge 调用里的 probeResults: null 不算数）
    const payload = /savePayload:\s*\{[^}]*\}/.exec(src);
    assert.ok(payload, '必须存在 savePayload: { ... } 实参');
    const literal = payload[0];
    for (const k of ['configName', 'formValues', 'probeResults', 'loadedNamedEntry']) {
      assert.ok(new RegExp(`\\b${k}\\b`).test(literal), `savePayload 缺少契约键 ${k}`);
    }
    // 保存先行：前端不得再产出探测档位（payload 内 probeResults 恒 null）
    assert.ok(/savePayload:\s*\{[^}]*probeResults:\s*null/.test(src), 'savePayload.probeResults 必须是字面量 null');
  });

  test('setStatus dep 兜底默认 kind（否则成功态类名变 status undefined）', () => {
    const src = read(SETTINGS_HTML);
    assert.ok(/setStatus:\s*\(msg,\s*kind\)\s*=>\s*setStatus\(msg,\s*kind\s*\|\|\s*'success'\)/.test(src),
      'runSaveFlow 的成功分支只传 msg，dep 必须补默认 kind');
  });
});
