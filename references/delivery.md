# 交付复核表

## 工单如何选行和取列

以下规则见[合成双表示例](../examples/panels/plan.json)。表名和列名不要照搬。每张表的 source 既可选择物理视图，也可从快照和审计记录重建。执行顺序为重建、筛选、取列、标签映射、核对、回读。

- records 与 cells 按 source_id 精确选择配方中的一个来源。两者都有 input.原列名、key.维度、source、record。records 每条原记录一行，m1、m2 等按该来源 measures 的顺序编号。cells 每个指定来源格一行，使用 cell 前缀。例如 m1.raw 与 cell.raw。原始空串与 JSON null 在 CSV 中均留空，可通过 flags 和快照区分。列顺序和原顺序由计划与快照决定。
- 两种前缀后都可以写 audit.csv 中的字段名，另有 kept、group_state 和 rule_ref。kept 仅在选用时有值，value 是经过单元检查的候选。state 说明单元含义，action 说明最终处置。若工单要求重复行保留自己的合法值，应按要求选择相应列。只有同键、同指标等价才认定重复。
- matrix 按完整规范键横排，metrics 是指标名到唯一简短别名的对象。所有出现的指标必须映射。别名后接 value、unit、operator、limit、lower、upper、center、spread、state、members、uids、selected_uid、flags、group 或 rule_ref。缺键单列。无此指标记录时 members 为 0，state 为 not_observed。原表有该格却缺失时 state 为 missing。全空实体仍在。禁止将不同论文或不同统计量错误拼接。
- quality 每个出现的指标一行。点值冲突、限值冲突、分量冲突与混合待核组分别计入 conflict_groups、limit_conflicts、compound_conflicts 和 mixed_reviews。metric 与 rule_ref 标识指标与规则位置。输入格状态包括 missing、not_measured、not_detected、censored、interval、plusminus、invalid、review、other_state、valid_candidates，合计等于 source_cells。zero_candidates、converted、soft_range、iqr_review 是可重叠标记。converted 计执行换算的来源格，包含换算过的限值或不合格候选。unkeyed 为缺键格。完整键中 repeated_groups 是重复组数，excess_cells 是超出每组首格的格数，conflict_groups 仅计点值冲突组。逐指标核对 source_cells = unkeyed + groups + excess_cells，groups = kept + no_point_groups。kept_zeros 只计保留的数值真零。比例用 claims 另算。
- by 填写非空的交付列名，facts 按该列实际标签计算各组行数与 profile。quality 每个分组恰好一行时，还可用 counts 读取最终表的整数列。示例路径为 `["quality.csv","by","metric","void","counts","kept_zeros"]`。所有数字均从最终交付文件复算。
- execute.py 在新工作目录保存配置快照、脚本摘要、环境、分阶段日志、表摘要和复算结果。报告草稿不直接写入最终目录。失败时查看 execution.json 的进度和错误，在新工作目录重跑。若表已存在，先核对已有成品，不能只删错误行后宣称通过。

## 直接交付与报告校验

可运行 [演示计划](../examples/export.json) 搭配 [示例模板](../examples/template.json)。正式任务先读完整工单，再写自己的计划。

1. 在 tables 列出每张需交付的 CSV 或 TSV。path 为交付根目录内相对路径，source 取 groups.csv、audit.csv、clean.csv、held.csv、review.csv、near.csv 或以上四种重建方式之一。columns 按目标列序写「交付列名 → 视图列名」，用 key.site 等字段还原主键，行序采用源视图顺序。where 以源字段名映射允许值的字符串数组，多条件同时满足。map 可把交付列名映射到完整的标签转译字典，漏掉出现的标签会报错，仅接受状态、组状态、处置、理由和指标标签。
2. keys 要求非空且唯一。blank_unless 每项用 value、state、allowed 指定交付值列、状态列与允许非空的状态列表。状态属于列表时值必须存在，其他状态必须为空。profile 里列出需要反读计数的交付列，输出 blank、populated 和非空文本频数 counts，未出现的分类没有键。基于原始表和最终表的两套统计须分别命名。有合法类别全集时可用 domains 声明，例如 `{"measure":["mass","temp","status"]}`。实际出现的非空类别必须都在全集中，未出现的合法类别记为零。
3. claims 里每项指定 result 和 fact 两个路径数组。result 指向实际报告中的数值位置，fact 指向从交付表复算的数值。比例再填 denominator 路径和 places 位数，用整数余数精确判断是否处于半位，零分母拒算。rounding 默认 half_even，需传统四舍五入时填 half_up。scale 默认 1，报告百分数填 100。其他统计口径须另写断言。模板中已存在且为 null 的位置才会被回填，非空值必须与复算结果相等。未声明的字段不受此检查。
4. 第一次用 --write 生成新表并反读。第二次独立使用 --result 对照已提交格式的 JSON，逐列检查表头、行数、单元值、键、状态和绑定数字。每次另取新的 --facts 工作路径。表格行序、舍入、格式要求无法直接映射时改走自定义适配与 recount。不要把清洗工具的审计标签强塞进工单的交付列。
5. 完整键组不生成从未出现过的键和指标组合。缺键格在 audit 及 review 中按 key_review 单列。组内等价限值可折叠，矛盾限值进入 limit_conflict，混合非有效状态进入 mixed_review。跨源冲突的候选都保留在 audit，最终数值留空，不取平均。flags 取组内并集，不能全当选定行标记。

改规则后用 changes.py 比较两个已验证的、输入快照完全相同的运行目录。逐 UID 报告语义或量值变化 interpretation、仅选择变化 selection、仅提示变化 flags。不同快照或字段重定位会中止，必须按稳定源标识重新连接。差异表用于复查规则影响，不能代替科学因果判断。

## 从单元到成品

输出表与审计账本的粒度可能不同。先写出每张交付表的一行代表什么，再选重建方式。

| 工单要求 | 使用的数据 | 必做检查 |
|---|---|---|
| 每源行一条，列校正 | 以 source、record 回接快照，按 field 定位每一格 | 未指定列原样保留，行数守恒 |
| 每规范实体一行，宽表 | audit 的 key 全集和指标全集，按工单选值 | 透视前确认键加指标唯一，全缺失实体不丢，异源拼接需有授权 |
| 每观测一行，长表 | audit 按指定状态映射 | 只导出有效点值时再用 clean，缺失和检测限需保留则由 audit 重建 |
| 例外清单与去重轨迹 | held 加 clean 中软标记项 | 冲突按组和按行分别统计，duplicate_of 回指有效原记录 |
| 指标质量表 | 反读实际交付文件 | 每字段核验分母、状态、有效数、零值、异常和去重前后差额 |

例子中 tableA:6:1 的三段分别是来源、含表头的逻辑记录号、从 1 起的测量列序号。原文小于 0.005 g，换算成小于 5.000 mg，operator 存小于号、limit 存界值、value 留空。tableA:8:1 和 tableA:9:1 对应 125 与 130 mg，值本身合法但组内冲突，二者不进入 clean。审计表中的 value 是合法候选，只有 action=keep 才表示选用。flags 以 JSON 数组保存，key 为规范维度对象的 JSON 字符串，导出时用 json.loads 解析。

## 复算口径

- quality.json 按全部输入测量格及按指标汇总。missing_count 只计 state 恰为 missing 的格，missing_denominator 为去重前的全部指定格，比例四舍到小数点后 8 位。未测、未检出、删失、非法、待核和分类状态另计。若工单按实体或去重后计，必须重新确定分母，禁止照抄。
- 每个指标检查 cells = kept + other = 所有 states 之和 = 所有 actions 之和。flags 可重叠，禁止相加充作问题行数。真零只统计实际数值列，分别报告候选和保留值。检查 distinct_groups 与缺键、冲突组、无有效值组之间的关系。
- verify 会重读快照、对齐全部 uid 和原值，检查 clean 和 held 的分区、键唯一、重复引用、换算恒等式、逐组重建结果、例外记录、质量汇总及文件哈希。哈希用于发现意外改动，未覆盖外部交付适配代码，也不证明规则科学合理。
- 复制 examples/recount.json 为工作目录中的交付计划，按任务实际表名和列名修改。tables 每项接受读取格式选项、path、columns 全量有序表头、rows 期望行数、keys、unique、group_by、counts 频数字段、numeric 纯数值字段、blank 空码列表。只给确有契约依据的断言。numeric 在非空值中复算最小、最大、真零数，含不等号或混合类别的列先区分状态。columns 或 rows 不符以及 unique 下缺键或重键都会中止。每字段 absent 是 blank 的子集。核对 check.json 与 result.json，用程序对每个任务指标单独断言。
- 汇报每个数字的文件、字段、筛选条件、分子、分母和舍入规则。分母为零时按契约表达不可算。抽查最小值、最大值、边界相等、负数、零、首末行、同键异值和站点别名。复核示例必须来自本次数据。

## 解释与可再现性

只在要求或有助判断时绘图。按字段比较缺失构成用计数条形图并注明分母。连续量在同单位、同统计量、同质条件下画散点或箱线图，小样本优先逐点展示。时间顺序明确时才连线，不跨缺口插值。没有个体数据、权重、组间独立性和抽样设计时，不用汇总行反推总体误差、执行显著性检验或声称异常就是实验错误。若还有疑点，列清受影响记录、现有证据、处理及需要原作者确认的内容。

在允许的交付范围内记录原文件哈希、脚本版本或哈希、配方、适配器、Python 版本、命令和复核摘要。源表可能含以等号等开头的文本，按文本读取原始审计 CSV，避免电子表格自动执行；展示用转义要另存副本。重跑使用新目录，对比输出哈希和审计差异。
