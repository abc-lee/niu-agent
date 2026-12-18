"""回归：autouse 隔离夹具 `_isolate_niu_config` 不得把隔离产物写进测试的 tmp_path。"""

import os
from pathlib import Path


def test_isolate_niu_config_does_not_pollute_tmp_path(tmp_path):
    import niu_api.config as cfg_mod

    entries = {p.name for p in tmp_path.iterdir()}
    assert "isolated-niu" not in entries, f"tmp_path 被隔离配置污染: {sorted(entries)}"
    assert "isolated-home" not in entries, f"tmp_path 被隔离 HOME 污染: {sorted(entries)}"

    cfg = Path(cfg_mod.CONFIG_PATH)
    assert cfg.name == "user-config.json"
    assert cfg.parent.name == "config"
    assert cfg.parent.parent.name == "isolated-niu"
    base = cfg.parent.parent.parent
    assert base.name.startswith("niu-isolation")
    assert base != tmp_path
    assert base not in tmp_path.parents
    assert tmp_path not in base.parents

    # HOME 指向隔离 base 下，不指向 tmp_path
    assert Path(os.environ["HOME"]) == base / "isolated-home"
