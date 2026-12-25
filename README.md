# 科研汇总表清洗与交付核对

把原表、数据字典和工单转换为三份可相互核对的记录。原始单元保留原文和判定理由，按键合并的表保留没有有效点值的组，最终报告直接反读交付文件生成数字。

**适用范围**　从科研附表、汇总统计和转录记录整理可复查的长表。适合排查编码、数值格式、异常、单位、重复和统计口径问题。数据不离开运行机器。仅用 Python 3.9+ 标准库，无在线服务和额外依赖。版本 5.0，2026-12-25。

## 用一份工单生成与核对成品

[工单](examples/job.json)把输出列、报告数字与实际表格对应起来。下面是合成演示，创建临时输入、工作和交付目录。下载后在仓库根目录运行。

```sh
set -eu
W=$(mktemp -d)
mkdir -p "$W/in"
cp examples/summary.csv examples/example-dictionary.md "$W/in/"
printf '%s\n' '{"case_id":"synthetic","output_contract":{"required":["groups","points","unkeyed","conflicts","no_point_fraction","quality","uncertainties"]}}' > "$W/in/case.json"
python3 -B scripts/casework.py examples/job.json --input "$W/in" --work "$W/run" --out "$W/out"
python3 -B scripts/casework.py --check --input "$W/in" --work "$W/run" --out "$W/out"
python3 -B -c 'import json,sys; d=json.load(open(sys.argv[1],encoding="utf8")); print([d[k] for k in ("groups","points","unkeyed","conflicts","no_point_fraction")])' "$W/out/result.json"
```

末行示例输出为 `[25, 13, 1, 1, 0.48]`。25 个观测组中 13 组有点值，另有 1 个缺键单元单列，组内冲突 1 组。12 个没有点值的完整组占 48%。查看 out 下两张交付表和 result.json，再沿 run/bindings.json、run/qc.json 与 run/evidence/audit.csv 追溯数字。示例要求保留未解决记录，报告状态为 partial。可按[配置指南](references/casework.md)直接输入结构化字典。

**怎样核查一次温度换算**　对于带误差的 300 ± 2 K，只有中心值需要减去 273.15。若工单允许，工具将 26.85 和 2 分列保留，单点值留空。若两个来源报告不同的误差，同组数值进入复核。见[单位规则和示例](references/recipe.md)与[从字典到成品的测试](tests/test_fidelity.py)。新版也支持按来源单位识别特殊码、分别指定原表与字典编码，以及打乱行序后复核保留结果。

## 选择入口

- 已有结构化字典和一张长表。按[字段字典演示](examples/dictionary/README.md)指定真实列名和观测键，直接读取单位系数、阈值与缺失码，先确认哪些指标或规则没有覆盖。
- 多源或宽表。按下方双表示例编写规则与交付计划，执行一次清洗并反读核对。
- 需要逐步调试。见下面的单表演示、[配方字段](references/recipe.md)和[报告定义](references/delivery.md)。原始表与交付表应存放在不同目录。

## 从两张原表得到四份可核对的文件

就从这个例子开始。[合成工单和字典](examples/panels/README.md) 描述同一报告的宽表和长表。工单要求保留原行、区分均值与标准差、识别重复与冲突，并逐指标汇报。将源码下载解压，在本目录运行以下命令。

```sh
set -eu
W=$(mktemp -d)
E=examples/panels
python3 -B scripts/execute.py --input "$E" --config "$E" --work "$W/run" --out "$W/out" --template
cat "$W/out/matrix.csv"
cat "$W/out/quality.csv"
cat "$W/run/draft.json"
```

| 成品 | 每行代表什么 | 核对依据 |
|---|---|---|
| review.csv | 一条主表记录 | 6 行，保持原序、原文附注和原始单位 |
| supplement.csv | 一个附表单元 | 4 行，有重复引用、候选值、判定与依据 |
| matrix.csv | 一组批号和统计量 | 7 行，均值与标准差分开，全空实体保留 |
| quality.csv | 一项指标 | 2 行，原始单元、分组、保留点值分别计数 |

**先看 A03 和 A04。** A03 有 31 和 32 μm 两个候选，成品留空并标为冲突。A04 两个指标均有格子但都为空，仍占一行。A05 的厚度只能写成低于 5 μm，孔隙率从未报告。A06 的孔隙率是真零。单用一个空值标签会丢掉这些差别。

运行记录保存在工作目录。execution.json 记录脚本摘要、Python 版本、输入、进度和产物，facts.json 是成品复算值，draft.json 仅回填绑定的七个数字。交付给用户前，按实际工单补齐最终报告。第二次复算与逐步操作见[分步演示](examples/panels/README.md)。维护者可查看[第四版](https://github.com/simp1eby/evidence-table-qc/tree/53a4dab0d4f037070724bd4466b94d93d30421a2)、[第三版](https://github.com/simp1eby/evidence-table-qc/tree/b9e33fcaac0cacaa4d46928b989252c784140311)与[第二版](https://github.com/simp1eby/evidence-table-qc/tree/98de5a2be125c486bbc4ea518519e2bdc0c715f9)。

## 单表的分步复现

在本目录运行。示例所有数据均为合成材料，规则见 [示例工单](examples/example-dictionary.md)。本示例创建临时目录，无须账户或网络。

```sh
set -eu
W=$(mktemp -d)
python3 -B scripts/flow.py run --input examples --recipe examples/recipe.json --out "$W/run"
python3 -B scripts/deliver.py --run "$W/run" --root "$W/release" --plan examples/export.json --write --facts "$W/recount.json" --template examples/template.json --draft "$W/draft.json"
python3 -B scripts/deliver.py --run "$W/run" --root "$W/release" --plan examples/export.json --result "$W/draft.json" --facts "$W/verify.json"
diff examples/expected-quality.json "$W/run/quality.json"
cat "$W/draft.json"
echo "$W"
```

| 文件 | 可复核的示例结果 |
|---|---|
| run/audit.csv | 30 格，含原值、解析、转换、状态及处置 |
| run/groups.csv | 25 个完整键组，含缺失、检测限和冲突 |
| release/readings.csv | 13 组有点值，12 组留空 |
| release/unkeyed.tsv | 1 个缺键单元，单独交给人工核对 |
| draft.json | 从两张交付表反读的 5 项数值，含无点值比例 12/25 |

**如何复核**　选取 A-06，沿 source_ids 回查 tableA:8:1 和 tableA:9:1。两条原始记录在统一量纲后为 125 与 130 mg，组内冲突。再看 A-04 的限值列，它的点值为空，界值为 5 mg，符号为小于。前者需要消歧，后者有可用的上限。两者不能合成同一个缺失标记。

## 自己的表

1. 查看 [SKILL.md](SKILL.md)，按实际任务选择粒度、证据和交付文件。作为 Agent 技能使用时，安装包含本文件的整个目录，保留相对结构。
2. 根据 [配方说明](references/recipe.md) 和 [字典模板](references/dictionary.csv) 编写数据映射。不要把示例里的温度阈值、缺失码或分组键套到其他表。
3. 按 [交付复核](references/delivery.md) 定义目标表和报告数字。改规则后换目录重跑，用 changes.py 追踪每个受影响单元。变更源数据后按稳定源标识重新对齐。
4. 维护时把每个可复现的新问题缩成匿名输入，指定应有的数值、状态、处置和报告分母，再执行以下检查。

```sh
python3 -B -m unittest discover -s tests -v
python3 -B tests/comparison.py
python3 -B tests/stress.py
python3 -B tests/timing.py
python3 -B tests/dictionary_scale.py
python3 -B tests/edge_check.py
python3 -B tests/workorders.py
```

脚本不替人判断论文原意。缺少字典或出现冲突时保留证据并明确标注。默认不改写输入表，不用群体均值补空，不把汇总行视为个体样本。简单 XLSX 读原始标量，不计算公式或猜测日期格式。较大的数据集需另做分块和跨块核对。更多测量细节见 [方法与效果](SUBMISSION.md)。
