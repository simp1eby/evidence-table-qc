# 科研汇总表清洗与交付核对

把原表、数据字典和工单转换为三份可相互核对的记录。原始单元保留原文和判定理由，按键合并的表保留没有有效点值的组，最终报告直接反读交付文件生成数字。

**适用范围**　从科研附表、汇总统计和转录记录整理可复查的长表。适合排查编码、数值格式、异常、单位、重复和统计口径问题。数据不离开运行机器。仅用 Python 3.9+ 标准库，无在线服务和额外依赖。版本 2.0，2026-12-25。

## 本地复现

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
```

脚本不替人判断论文原意。缺少字典或出现冲突时保留证据并明确标注。默认不改写输入表，不用群体均值补空，不把汇总行视为个体样本。简单 XLSX 读原始标量，不计算公式或猜测日期格式。较大的数据集需另做分块和跨块核对。更多测量细节见 [方法与效果](SUBMISSION.md)。
