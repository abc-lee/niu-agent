// 保存编排（UMD：main.js require / 渲染进程 <script src> 双通道）
// 契约：docs/superpowers/plans/2026-12-14-save-not-gated-by-probe.md Task 5
// 原则：保存先行（probeResults 恒 null → 配置立即落盘）；格式化输出探测降级为后台任务，
//       只触发不等待（永不 await，探测端点不可达/永不响应都不能阻断保存返回）。

(function (root, factory) {
  if (typeof exports === 'object' && typeof module !== 'undefined') {
    module.exports = factory();
  } else {
    root.SaveFlow = factory();
  }
})(typeof self !== 'undefined' ? self : this, function () {

  /**
   * @param {object} deps
   * @param {Function} deps.saveConfig(payload) → {success:true}|{success:false,error}|Promise<同>
   * @param {Function} deps.triggerBackgroundProbe() 触发后端后台探测（可同步抛异常/可 reject）
   * @param {Function} deps.setStatus(msg, kind) 状态提示（kind='error' 为失败）
   * @param {object} input
   * @param {object} input.savePayload 待保存载荷（probeResults 由本函数强制置 null）
   * @returns {Promise<{saved: boolean}>}
   */
  async function runSaveFlow(deps, input) {
    let res;
    try {
      res = await deps.saveConfig({ ...input.savePayload, probeResults: null });
    } catch (e) {
      deps.setStatus('保存失败: ' + (e && e.message || e), 'error');
      return { saved: false };
    }
    if (!res || !res.success) {
      deps.setStatus('保存失败: ' + ((res && res.error) || '未知错误'), 'error');
      return { saved: false };
    }
    deps.setStatus('已保存。后台探测格式化输出档位…');
    // fire-and-forget：绝不 await——探测超时/挂死/抛异常都不影响已完成的保存
    try { void Promise.resolve(deps.triggerBackgroundProbe()).catch(() => {}); } catch {}
    return { saved: true };
  }

  return { runSaveFlow };
});
