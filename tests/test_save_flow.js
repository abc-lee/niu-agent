// 保存编排（lib/save-flow.js）定向测试——node:test 原生 API，断言 node:assert/strict
// 契约：docs/superpowers/plans/2026-12-14-save-not-gated-by-probe.md Task 5
//       （保存先行落盘 → 探测只触发不 await；saveConfig 抛异常必须被捕获）
const { test, describe } = require('node:test');
const assert = require('node:assert/strict');

const { runSaveFlow } = require('../ui/main/lib/save-flow.js');

// 假 deps：按调用顺序记录，便于断言「先保存、后触发探测」
function makeDeps(over = {}) {
  const calls = [];
  const statuses = [];
  const payloads = [];
  const deps = {
    saveConfig: async (payload) => {
      calls.push('saveConfig');
      payloads.push(payload);
      return { success: true };
    },
    triggerBackgroundProbe: () => { calls.push('probe'); },
    setStatus: (msg, kind) => {
      calls.push('setStatus');
      statuses.push({ msg, kind });
    },
    ...over,
  };
  return { deps, calls, statuses, payloads };
}

function savePayload() {
  return {
    configName: '默认',
    formValues: { llm: { model: 'm1', apiBase: 'http://base/v1' } },
    loadedNamedEntry: null,
    probeResults: { response_format_mode: 'json_schema', allowed_openai_params: ['response_format'] },
  };
}

describe('runSaveFlow', () => {

  test('saveConfig 先调用且 probeResults 恒为 null', async () => {
    const { deps, calls, statuses, payloads } = makeDeps();
    const input = { savePayload: savePayload() };
    const out = await runSaveFlow(deps, input);

    assert.equal(out.saved, true);
    // 顺序：保存 → 状态提示 → 触发探测（探针在保存之后）
    assert.deepEqual(calls, ['saveConfig', 'setStatus', 'probe']);
    // 传给 saveConfig 的载荷里 probeResults 被强制置 null（旧值不透传给保存层）
    assert.equal(payloads.length, 1);
    assert.equal(payloads[0].probeResults, null);
    // 其余载荷键原样透传，且不改入参
    assert.equal(payloads[0].configName, '默认');
    assert.deepEqual(payloads[0].formValues, input.savePayload.formValues);
    assert.equal(payloads[0].loadedNamedEntry, null);
    assert.equal(input.savePayload.probeResults.response_format_mode, 'json_schema');
    // 保存成功提示（非 error）
    assert.equal(statuses.length, 1);
    assert.notEqual(statuses[0].kind, 'error');
    assert.match(statuses[0].msg, /已保存/);
  });

  test('保存成功后触发探测但不 await（探测永不 settle 也立刻返回）', async () => {
    const never = new Promise(() => {});
    const { deps, calls } = makeDeps();
    deps.triggerBackgroundProbe = () => { calls.push('probe'); return never; };
    const started = Date.now();

    let timer;
    const timeout = new Promise((resolve) => { timer = setTimeout(() => resolve('__TIMEOUT__'), 200); });
    timer.unref();
    try {
      const out = await Promise.race([runSaveFlow(deps, { savePayload: savePayload() }), timeout]);
      assert.notEqual(out, '__TIMEOUT__', '探测未 settle 时保存流程必须已经返回');
      assert.equal(out.saved, true);
      assert.deepEqual(calls, ['saveConfig', 'setStatus', 'probe']);
      assert.ok(Date.now() - started < 200);
    } finally {
      clearTimeout(timer);
    }
  });

  test('saveConfig reject → saved=false 且状态为 error，不触发探测', async () => {
    const { deps, calls, statuses } = makeDeps({
      saveConfig: async () => { calls.push('saveConfig'); throw new Error('磁盘写入失败'); },
    });
    const out = await runSaveFlow(deps, { savePayload: savePayload() });

    assert.equal(out.saved, false);
    assert.deepEqual(calls, ['saveConfig', 'setStatus']);
    assert.equal(statuses.length, 1);
    assert.equal(statuses[0].kind, 'error');
    assert.match(statuses[0].msg, /磁盘写入失败/);
  });

  test('saveConfig 返回 success:false → 不触发探测', async () => {
    const { deps, calls, statuses } = makeDeps({
      saveConfig: async () => { calls.push('saveConfig'); return { success: false, error: '配置名字不能为空' }; },
    });
    const out = await runSaveFlow(deps, { savePayload: savePayload() });

    assert.equal(out.saved, false);
    assert.deepEqual(calls, ['saveConfig', 'setStatus']);
    assert.equal(statuses.length, 1);
    assert.equal(statuses[0].kind, 'error');
    assert.match(statuses[0].msg, /配置名字不能为空/);
  });

  test('触发探测抛异常不影响 saved=true', async () => {
    const a = makeDeps();
    a.deps.triggerBackgroundProbe = () => { a.calls.push('probe'); throw new Error('探测端点不可达'); };
    const outA = await runSaveFlow(a.deps, { savePayload: savePayload() });
    assert.equal(outA.saved, true);
    assert.deepEqual(a.calls, ['saveConfig', 'setStatus', 'probe']);

    const b = makeDeps();
    b.deps.triggerBackgroundProbe = () => { b.calls.push('probe'); return Promise.reject(new Error('探测后端 500')); };
    const outB = await runSaveFlow(b.deps, { savePayload: savePayload() });
    assert.equal(outB.saved, true);
    assert.deepEqual(b.calls, ['saveConfig', 'setStatus', 'probe']);
  });
});
