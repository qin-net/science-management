# 门禁与需求映射检查

## check.sh

```bash
#!/usr/bin/env bash
# 一次跑完全部检查，跑完再汇总失败。
set -uo pipefail

failed=()
step() {
  local name="$1"; shift
  echo "==> $name"
  "$@" || failed+=("$name")
}

step "secrets"       python3 scripts/check_secrets.py
step "requirements"  python3 scripts/check_requirements.py
step "lint"          <lint command>
step "typecheck"     <typecheck command>
step "tests"         <test command>
step "migration"     <migration drift command>
step "build"         <build command>

if [ ${#failed[@]} -gt 0 ]; then
  echo "FAILED: ${failed[*]}" >&2
  exit 1
fi
echo "all checks passed"
```

规则：

- 不用 `set -e`，否则第一个失败就中断，看不到全貌。
- 每个 step 打印名字，日志里能定位到哪一步。
- 门禁里不放需要人工判断的事。
- 干净环境能跑通；依赖本机残留状态的检查不算门禁。

## check_requirements.py

核心逻辑（完整脚本见 `scripts/check_requirements.py`）：

1. 从需求文档提取全部功能 ID。
2. 与 `specs/REQUIREMENTS.md` 的行比对，缺一个就失败。
3. 校验状态词在允许集合内。
4. 状态为「完成」但证据列为空，失败。

需求因此不会被静默删除，状态不会被随意发明，「完成」不能空口宣称。

## 落地顺序

1. 先有测试命令，再有 check.sh。
2. 先有需求 ID，再有映射检查。
3. 先有密钥扫描，再允许提交。
4. CI 与本地用同一条命令。
