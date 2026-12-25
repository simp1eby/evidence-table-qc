# 合成工单 · 两张材料汇总表

同一篇虚构的材料报告内，主表为宽表，附表为长表。同一批号、统计量和指标代表同一观测。只合并大小写与全半角差异。均值 mean 和标准差 sd 是不同观测。输入记录号在源内唯一。全空行、缺批号记录、附注文本不得消失。禁止插补或用汇总量推算总体。数据全部为本示例编写。

## thickness

厚度统一为 μm。毫米乘 1000，负数无效，数值 −777 表示缺失。限值折算后保留小于号与上限，禁止当作点值。

## void

孔隙率以百分数表示，ratio 乘 100，结果应在 0 至 100 内。ND 表示未检出，真零保留。标准差按相同的线性尺度转换。

## 重复与交付

同键等值优先主表，冲突保留候选、最终点值留空。没有记录的指标标 not_observed，记录存在而单元为空标 missing。

1. 交付主表逐行复核表。保持输入行序，保留原记录号、批号、统计量、原文数值和附注，另列规范批号及两个指标各自的选用值、状态、处置。缺键行不得进入点值。
2. 附表按来源编号列出每格原始数、原单位、目标单位、候选和实际选用值、状态、处置、重复引用、限值和证据。
3. 合并两表，按实际完整批号与统计量组合输出宽表。不得凭空生成批号与统计量的组合。每个指标附来源格编号，保留全空实体。核算各统计量的行数、有效值数和异常状态频数。
4. 输出逐指标质量表。核对报告中的完整实体数、保留的标准差行数、均值行的厚度冲突数、主表缺键行数、附表重复格数、可用厚度数和孔隙率真零数。首次生成与反读复核使用不同的统计文件。

在作品根目录运行以下命令。plan.json 的列名和规则应随真实工单修改。stats.json 中 by 的键来自实际交付列的内容。

```sh
set -eu
E=examples/panels
W=$(mktemp -d)
python3 -B scripts/flow.py run --input "$E" --recipe "$E/recipe.json" --out "$W/run"
python3 -B scripts/deliver.py --run "$W/run" --plan "$E/plan.json" --root "$W/out" --write --facts "$W/stats.json" --template "$E/template.json" --draft "$W/report.json"
python3 -B scripts/deliver.py --run "$W/run" --plan "$E/plan.json" --root "$W/out" --result "$W/report.json" --facts "$W/check.json"
diff "$W/stats.json" "$W/check.json"
cat "$W/report.json"
cat "$W/out/matrix.csv"
```

示例验收时应保留 6 行主表和 4 行附表。两表共 16 个来源格，2 个缺键格单列，14 个可分组来源格形成 12 个观测组，再连接为 7 个实体。A01 的均值和标准差各占一行，A03 厚度冲突，A04 两格均为空，A05 仅报告上界，A06 孔隙率为真零。详见 [自动核对](../../tests/test_layout.py)。
