# 配方字段与处理顺序

配方为 UTF-8 JSON。数值常量建议写十进制字符串，避免 JSON 浮点舍入。运行样例不依赖平台。

```sh
# 从技能根目录启动
W=$(mktemp -d)
python3 -B scripts/flow.py run --input examples --recipe examples/recipe.json --out "$W/demo"
python3 -B scripts/recount.py --root "$W/demo" --plan examples/recount.json --out "$W/check.json"
python3 -B tests/test_flow.py
```

## 输入布局

- sources 每项写唯一字符串 id 和相对 input 的 path。允许同一文件的多张工作表。多源同键视作同一测量时，priority 数字越小优先级越高，默认 0。只有可等价合并的值才按优先级选择。并列按 source、数值行号、uid 排序。
- 指定 format 可覆盖扩展名。CSV/TSV 可设 delimiter、encoding 和 skip 跳过前导记录。自动尝试 UTF-8 含 BOM、带 BOM 的 UTF-16 以及 GB18030，编码有歧义时对照原文显式指定。默认逗号，TSV 默认制表符。保留 CSV 引号内换行。行号按逻辑记录从 1 起算，含表头。错列、重名表头需先定位，禁止静默跳行。
- JSON 使用对象数组，嵌套数组用 pointer 路径段，如 ["data","tables",0,"rows"]。JSONL 每行一个对象。数值按原始字面字符串读取。缺字段、null 和空字符串可从 flags 和原始快照区分。简单 XLSX 可用 sheet 选表，读原始标量，不解析日期样式、合并区域、格式化百分数、前导零显示或公式。多表未选、遇公式和过大解压体积会报错。需要时写专用适配器，独立校验原值与显示精度。
- keys 以规范维度为键，源列为值。可在 source 内覆盖映射，相同数据实体的维度集合必须一致。要隔离不同源，在预处理时增添表或来源维度。行序号不能冒充稳定实体键。
- measures 是待处理单元列表。长表用 metric_col，宽表用固定 metric。每项需 value 列名，可选单位列 unit 或固定 fixed_unit、注释列 annotation。wide 格式例如以下片段。

```json
{
  "keys":{"site":"样点","period":"月份"},
  "sources":[{"id":"sites","path":"sites.tsv","measures":[
    {"metric":"mass","value":"含量","unit":"单位","annotation":"标记"},
    {"metric":"temp","value":"温度(K)","fixed_unit":"K"}
  ]}],
  "metrics":{
    "mass":{"target":"mg","min":"0","units":{"g":["1000"]}},
    "temp":{"target":"°C","units":{"K":["1","-273.15"]}}
  }
}
```

## 证据与可选规则

在每个指标写 basis，标出规则来源的文件、版本、页表或逻辑行。它会出现在 groups.csv、review.csv 和 impact.json。需要区别同一指标内多条规则时，在配方旁另存 [规则证据表](dictionary.csv)。示例中的链接只指向演示字典。

| 字段 | 何时开启 | 示例与核查 |
|---|---|---|
| numeric_tokens | 字典明确同一数值的不同写法表示同一特殊码 | {"-999":"missing"} 匹配 -999.0、−9.99e2 等。在原始量纲判定，不能对换算结果再次判码。只适用于点值，限值仍需按工单核查。若字典只规定精确文本则使用 tokens。 |
| normalize 的 utc 操作 | 绝对时刻是自然键的一部分，允许统一到 UTC | {"time":["utc"]} 只接受有明确时区的 ISO 时间，保留最多六位小数秒。无时区、非法日期、未知偏移 -00:00 或更高精度会进入 key_review。日期、相对时间和时间窗另行定义。 |
| 单位与数字 | 乘号、指数或单位含排版空白 | 1.2 × 10^−2 g 可按字典折算为 12 mg。数字内部的空格不会自动拼接。数字脚注需额外证据。 |

每个扩展都可单独关闭。只有在证据支持时才沿用转换。单位换算表不能把不同物理量混在一个指标里。温度、温差和标准差须分别定义。数据字典若自相矛盾，先解决冲突或列为待核，不以最后读到的值自动覆盖。

## 规则词典

1. 数值先保护排版字符。带明确乘号的科学计数法如 2×10⁻³ 可读为 0.002，留下 typeset_exponent 标志。孤立的上标、下标或带圈数字可能是脚注、指数或编号，转入 ambiguous_printed_digit 复核。遇到这些值时对照原文并写明转换依据，禁止直接去掉符号。平方、立方单位建议放入独立单位列。随后比较用 NFKC、去首尾空白、Unicode 减号归一、去零宽空格。保留原始快照。若规范化会造成有意义的代码碰撞，先在适配器显式映射。normalize 按键维度指定有序操作，metric_ops 作用于指标。操作包括 spaces 压缩空白、compact 去全部空白、casefold、upper、dashes，以及 {"lookup":{"原码":"规范值"}} 或 {"pattern":"^ID-","replacement":""}。missing_keys 按维度列出无效键数组，空键始终隔离。fuzzy_fields 为允许检查的键维度列表，只在其他维度和指标完全相同的块中报告一次增删改字符的键对。连续数字编号容易误报，默认关闭。
2. metrics 以规范指标名为键。tokens 把清洗后字面符号映射到状态，局部规则覆盖全局。空串默认 missing。没有预置 ND、NA、破折号、负值或 0 的医学或科学语义。根据字典分别设置 not_measured、not_detected、missing、invalid 等。annotations 独立映射非空注释，pass 表示继续，其他状态直接隔离，未知标记复核。注释优先于值码，冲突时需查看原文。valid 为保留字。若检测限只见于脚注，单独关联脚注来源，切勿虚构数值界限。
3. value_ops 与 unit_ops 为单指标修复操作，语法同 normalize。例如仅有证据表明星号属于脚注时移除末尾星号。原 tokens 先匹配，值修复后再匹配。kind 为 category 时必须提供 codes 及 target，纯类别可用空目标单位。代码表与注释表的键也做相同的字符规范化，规范化后解释冲突时停止。未知码不自动归并。分类码 0 不算数值真零。
4. 数值默认 radix 为小数点，若要解析 1.234,50 则明确指定 radix 为逗号、thousands 为点。支持十进制、科学记数法、×10^、全角数字、前置不等号和已知后缀单位。数值尾部百分号只在列明单位字典时转换。target 自动具备恒等换算。units 用原单位映射 [系数,偏移]，目标值等于原值乘系数再加偏移，系数必须为正。default_unit 只能在有字典依据且未出现单位时使用。无量纲量显式给 target 空串。拒绝单位冲突和格式不明的值。温差、SD 与绝对温度应分别配置，尺度量通常无偏移。非线性或循环小数系数须单独声明精度并写适配器。
5. 数值按 64 位十进制有效数字运算，超精度触发错误。min、max 为闭界，gt、lt 为严格界限。违规则 candidate 留存，value 为空。warn_min 和 warn_max 只标记。带不等号者存 operator 和转换后的 limit，不进入点值比较。若工单另有界限合理性检验，需对 limit 独立执行。
6. 每个规范键和指标构成一组。有效值同值才做等价折叠。若启用 tolerance，则要求整组极差不超过该绝对容差，禁止链式近邻合并。异值冲突组不选代表。有效和非有效状态共存默认 mixed_review，工单允许时选 mixed 为 keep_valid，仍保留其他状态记录。纯缺失或无效组不进入 clean，但保留在 audit。若原工单要求以整行为单位选权威版本或按字段互补，用审计表另做行级判定，严防拼接出虚假记录。
7. 可按指标设置 iqr 为 {"by":["panel"],"min_n":8,"factor":"1.5"}。仅在去重后有效数值内按同质键分层。按位置 (n−1)p 线性插值，严格超出 Q1−k IQR 或 Q3+k IQR 者加 iqr_review，不改数。样本不足或 IQR 为零跳过。阈值与分层必须说明依据。
