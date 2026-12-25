# 从字段字典到清洗结果

这是合成示例。每条记录是已汇总的观测，paper、site、stat 和指标共同确定观测。按原文保留站点前导零，均值与标准差独立。重复值只在统一单位后等价才折叠，冲突全部待核。检测限须保留方向和界值。硬边界外的候选不能作点值，软标记须保留。禁止插补与总体推断。

[qc.tsv](qc.tsv) 每行定义一个指标的一个来源单位。D1 为长度列，D2 为绝对温度，D3 为无量纲占比转百分数，D4 为质量。D4 本批没有测量数据。字典给定各指标硬界及可选警戒值。长度的 −777 是数值型缺失码，负号和小数点写法等价，ND 表示未检出。温度与比例的 NA 表示缺失。只使用字典明确给出的别名。

## 直接复现

在作品根目录执行。下列命令显式指定数据列和分组键，字典仅映射四个中文表头，换算系数、偏移、上下限、警戒值、特殊码、别名和原始证据均直接读取。qc.tsv 包含真实制表符。

```sh
set -eu
W=$(mktemp -d)
python3 -B scripts/from_dict.py --input examples/dictionary --work "$W/fit" \
  --table measurements.csv --dictionary qc.tsv --keys paper site stat \
  --metric meas --value reading --unit units \
  --map metric=参数 --map target=目标单位 --map unit=原始单位 --map factor=系数
cat "$W/fit/coverage.csv"
cat "$W/fit/evidence/clean.csv"
python3 -B scripts/flow.py verify --out "$W/fit/evidence"
```

**示例结果**　18 格、15 个完整观测组、6 个选用点值。缺失 2 格，另有 1 个未检出、1 个限值、2 个硬界外值。km 缺少转换依据，unknown 无指标定义，另有一格缺站点。三者均需复核。此外有 1 个同键数值冲突组，须在审计表单独追踪。不能把 review_cells 当作所有异常的总数。

## 如何核查字典

1. 核对 mapping.json 中的列映射和 unmapped_dictionary_columns。读取规则前后检查文件摘要。遇到未知列，先看它是否另有限制，核实后再决定能否交付。rules.csv 列出换算证据，recipe.json 保存完整规则，dictionary.tsv 保留本例字典原文，其他扩展名按来源文件保留。
2. coverage.csv 将字典指标与表中实际出现的指标取并集。一个指标可以有多个来源单位。查看无数据、无规则、未知单位和缺键项。evidence/ 下保存来源快照、原值、处理依据、完整观测组、可用点值和质量统计。默认允许目标单位恒等转换。若字典另有限制须专门检查。
3. 选取原表第 2、3 条逻辑记录。它们的 1.20 cm 与 12 mm 数值相等且统计量相同，第二格指向第一格。逻辑记录 4 是标准差，单独保留。第 9 条记录的 331.15 K 等于 58 °C，超过软阈值 55，仍在硬界内。第 16、17 条为 15 和 16 mm，不能平均。
4. 调整字典后用新目录复跑。相同数据快照下可运行 changes.py 比较两个 evidence 目录。自动测试把温度上限从 75 改为 50，警戒值从 55 调为 45，仅第 9 条记录的判定改变。另有手写参照、缺项、别名冲突、单位冲突和列映射错误测试，见[验证脚本](../../tests/test_dictionary.py)。

## 输入约束

| 角色 | 约束 |
|---|---|
| metric、target、unit、factor | 每行必填。转换为输入数值乘正系数加偏移。无偏移时 offset 默认 0 |
| min、max、gt、lt | 目标单位下的闭界或严格界。警戒值用 warn_min 与 warn_max，仅标记 |
| missing、not_measured、not_detected、invalid | 每格填一种明确的文本代码。空白意味着该行未给出代码。原表数值单元本身为空则判缺失 |
| numeric_missing、alias、basis | 同一数值的缺失码、指标别名、额外依据。不同代码可另列相同行，解释不能矛盾 |
| unit_numeric_missing | 限本行来源单位的数值缺失码，先于换算。仅有条件生效的码不要再放进通用缺失码 |
| compound | 按字典解释区间 interval 或中心与误差 plusminus，二者并用时用竖线连接 |
| tie_break | 默认 stable，明确要求同来源先取首行时填 first |
| tolerance | 同一指标重复组的允许绝对极差。只有字典明确时设置 |

可用 --stable-id 声明表中唯一且非空的来源记录号列。按导出设置使用 --table-encoding 与 --dictionary-encoding 显式指定不同编码，如 gb18030。缺省时先识别 BOM，再尝试 UTF-8 与 GB18030，仍须对照字典核查表头和代表值。

内置路径针对单个长表和结构化数值字典。列名大小写敏感，角色未重命名时直接使用同名表头。支持简单 CSV、TSV、记录对象数组 JSON、JSONL 或单表 XLSX。请用 [手写配方](../../references/recipe.md) 处理多级表头、单位散落在脚注、特殊取整、整行权威版本和一格多统计量。必要时另写适配器。保留原材料和编号，切勿猜测代码或合并语义不同的观测。
