# 从工单到核对后的成品

按工单准备一份 job.json。读取材料和判定规则仍需人或 Agent 完成。工具负责按规则清洗、留存快照、生成表格、读回表格、将实际数字写入指定位置，并重算核对。Python 3.9+，无网络请求。

## 从一份配置开始

```json
{
  "recipe": "recipe.json",
  "tables": {
    "clean.csv": {
      "source": "groups.csv",
      "columns": {"id":"key.site","measure":"metric","x":"value","state":"state","ids":"uids"}
    },
    "qc.csv": "quality"
  },
  "result": {
    "status":"partial",
    "sources":["clean.csv","qc.csv"],
    "n":{"$rows":"clean.csv"},
    "valid":{"$count":["clean.csv",{"state":"valid"}]},
    "blank_rate":{"$rate":["clean.csv",{"x":""},{},4,1]},
    "uncertainty":"Conflicts require comparison with original tables."
  }
}
```

此片段只演示字段映射。使用实际表头、主键、数据字典和输出约定重写。不要照抄状态或不确定性。完整演示见[示例工单](../examples/job.json)。

| 顶层字段 | 用法 |
|---|---|
| recipe | 嵌入[配方对象](recipe.md)或指定相对 job.json 的配方路径。来源表路径始终相对输入目录 |
| dictionary | 与 recipe 二选一。直接指定[结构化字典](../examples/dictionary/README.md)，示意见下文 |
| references | 需要保留的输入目录相对路径数组，例如脚注、字典。已有的 case.json 和 task.md 自动保存。保留所需材料即可 |
| tables | 以输出文件相对路径为键。值可直接写视图名，或按[交付说明](delivery.md)写单表对象，无须重复 path。columns 可省略、列出原列名或按目标列名映射 |
| result | 逐字遵循输出契约的嵌套对象，至少一个计算字段。自动保留输入 case_id 的类型。状态、说明、证据定位、未知项和处理决定须据实填写 |

以下命令从仓库根目录运行，不使用平台数据。调用会直接读取规则表和 18 个原始单元，只在工作目录产生核对材料。

```sh
set -eu
W=$(mktemp -d)
printf '%s\n' '{"dictionary":{"table":"measurements.csv","dictionary":"qc.tsv","keys":["paper","site","stat"],"metric":"meas","value":"reading","unit":"units","rename":{"metric":"参数","target":"目标单位","unit":"原始单位","factor":"系数"}}}' > "$W/job.json"
python3 -B scripts/casework.py "$W/job.json" --input examples/dictionary --work "$W/run"
cat "$W/run/compiled/coverage.csv"
python3 -B scripts/casework.py --check --input examples/dictionary --work "$W/run"
```

dictionary 可补充 table_encoding、dictionary_encoding、stable_id。若出现未映射限制、不同统计量的独立范围或复杂规则，先核实 compiled/mapping.json 和 coverage.csv，再以 compiled/recipe.json 副本为基础切换 recipe 路径。不要覆盖原始输入。

## 报告如何取数

使用最终交付列名和最终文本比较，区分空串、字符 0 和不存在的列。每个绑定只含一个操作。支持嵌套数组和对象。例如按站点统计缺失率时，分母条件同时作用于分子。

| 写法 | 取值 |
|---|---|
| `{"$rows":"clean.csv"}` | 反读交付行数，不含表头 |
| `{"$count":["clean.csv",{"state":"missing"}]}` | 满足全部条件的行数。已知列中没有命中则为 0 |
| `{"$rate":["clean.csv",{"state":"missing"},{"id":"A"},4,100]}` | 站点 A 缺失数除以 A 的交付行数，乘 100 后取 4 位，正中间舍入到偶数。末项 1 表示比例。零分母停止，需要自行按约定写 null 并说明 |
| `{"$data":"clean.csv"}` | 完整交付记录数组，单元为文本。仅供契约要求内嵌文本记录时使用 |
| `{"$qc":["total","kept_zeros"]}` | 取证据表中去重后保留的真零数。此类绑定按证据统计，过滤后的成品总数应改用上方成品绑定 |
| `{"$qc":["metrics","mass","source_missing_fraction"]}` | 原质量指标 mass 的缺失格数除以该指标输入格数。group_no_point_fraction 的分母是完整键组，零组时为 null。均保留至多 8 位小数 |

## 输出、复核和失败恢复

- 无 --out 时默认在工作目录 stage 生成 readings.csv、quality.csv 和 review.csv。若已写 tables，按指定计划生成。查看 qc.json、evidence/impact.json 和 evidence/review.csv，沿 uid 回查原表，材料序号与摘要按 inputs.json 键的保存顺序对应 references/0、references/1 等。
- --out 只交付 tables 指定的表和 result.json，要求显式声明 tables、result 和真实输入 case.json。需要其他文件时按工单另行保留相应原始快照、规则、代码和日志。工作目录另含执行日志 execution.json、列计划 plan.json、反读统计 facts.json、报告字段来源 bindings.json 以及 evidence 中的逐格记录。
- 先在工作区复算并检查基本契约，再写成品，最后重新反读。遇已有同名成品停止，唯一特例是本工具同一案例的未完成 seed 检查点。文件系统故障可能留下部分输出，先检查 execution.json，使用新目录恢复。--check 复核已有的交付内容和保存的计划，不改写文件。
- 更改规则必须换目录重跑。工单中手填的文字和数值不会自动获得科学验证。contract 仅支持常用约束的一部分，仍须核对文件清单、单位、精度、异常说明及所有嵌套要求。百分比按交付表算，避免混用来源单元和观测组。首行规则仅在明确指定时适用。
