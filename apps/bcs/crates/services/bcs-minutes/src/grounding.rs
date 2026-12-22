//! Lexical guardrails for cited text, not general semantic entailment. Never
//! use a neighbouring, uncited message to justify a value or condition.
use std::collections::BTreeSet;

fn normalize_number(raw: &str) -> String {
    let raw = raw.replace(',', "");
    let (whole, fraction) = raw.split_once('.').unwrap_or((&raw, ""));
    let whole = whole.trim_start_matches('0');
    let whole = if whole.is_empty() { "0" } else { whole };
    let fraction = fraction.trim_end_matches('0');
    if fraction.is_empty() {
        whole.to_owned()
    } else {
        format!("{whole}.{fraction}")
    }
}

fn markdown_ordinal(text: &str, start: usize, end: usize) -> bool {
    let line_start = text[..start].rfind('\n').map_or(0, |i| i + 1);
    let mut prefix = text[line_start..start].trim_start();
    if let Some(rest) = prefix.strip_prefix("- ") {
        prefix = rest.trim_start();
    }
    while let Some(rest) = prefix.strip_prefix('#') {
        prefix = rest.trim_start();
    }
    if !prefix.is_empty() {
        return false;
    }
    let rest = &text[end..];
    (rest.starts_with('.') && rest[1..].chars().next().is_some_and(char::is_whitespace))
        || (rest.starts_with(')') && rest[1..].chars().next().is_some_and(char::is_whitespace))
}

const UNITS: &[&str] = &[
    "人民币",
    "美元",
    "欧元",
    "英镑",
    "日元",
    "小时",
    "分钟",
    "毫秒",
    "公里",
    "厘米",
    "平方米",
    "公斤",
    "元",
    "万",
    "千",
    "百",
    "十",
    "个",
    "台",
    "套",
    "件",
    "人",
    "天",
    "周",
    "月",
    "年",
    "日",
    "时",
    "秒",
    "米",
    "吨",
    "克",
    "升",
    "页",
    "条",
    "项",
    "批",
    "次",
    "位",
    "座",
    "间",
    "本",
    "盏",
    "块",
    "箱",
    "%",
];

fn unit(s: &str) -> &'static str {
    UNITS
        .iter()
        .copied()
        .find(|u| s.trim_start().starts_with(u))
        .unwrap_or("")
}

// Keep decimals and actual groups of three digits together; punctuation in
// lists (12,15) and version strings must not silently change their value.
fn number_end(text: &str) -> usize {
    let digits = |s: &str| s.bytes().take_while(u8::is_ascii_digit).count();
    let mut n = digits(text);
    if n <= 3 {
        while text[n..].strip_prefix(',').is_some_and(|s| digits(s) == 3) {
            n += 4;
        }
    }
    if let Some(rest) = text[n..].strip_prefix('.') {
        let fraction = digits(rest);
        if fraction > 0 {
            n += 1 + fraction;
        }
    }
    n
}

type Quantities = BTreeSet<(String, &'static str)>;

fn quantities(text: &str) -> Quantities {
    let mut out = BTreeSet::new();
    let mut offset = 0;
    while let Some(i) = text[offset..].find(|c: char| c.is_ascii_digit()) {
        let start = offset + i;
        offset = start + number_end(&text[start..]);
        if !markdown_ordinal(text, start, offset) {
            out.insert((
                normalize_number(&text[start..offset]),
                unit(&text[offset..]),
            ));
        }
    }
    out
}

// Project the unit of a simple Markdown column onto bare numeric cells only.
// Leave prose and complex cells intact. Use the same projection on both sides.
fn facts(text: &str) -> String {
    let mut columns = Vec::new();
    let mut out = String::new();
    for line in text.lines() {
        if line.starts_with("【原文分片 ") && line.ends_with('】') {
            continue;
        }
        let line = line.trim().replace("**", "");
        if !line.starts_with('|') || line.contains("\\|") {
            columns.clear();
            out.push_str(&line);
        } else {
            let cells = line.trim_matches('|').split('|').map(str::trim);
            if columns.is_empty() {
                columns = cells
                    .clone()
                    .map(|cell| {
                        let label = cell.rsplit(['（', '(']).next().unwrap_or_default();
                        let u = unit(label);
                        if label == u || label[u.len()..].starts_with(['）', ')', '/']) {
                            u
                        } else {
                            ""
                        }
                    })
                    .collect();
            }
            for (index, cell) in cells.enumerate() {
                out.push('|');
                out.push_str(cell);
                if !cell.is_empty()
                    && number_end(cell) == cell.len()
                    && let Some(u) = columns.get(index)
                {
                    out.push_str(u);
                }
            }
        }
        out.push('\n');
    }
    out
}

#[derive(Clone, Copy, PartialEq, Eq, PartialOrd, Ord)]
enum Mode {
    Asserted,
    Negative,
    Open,
}

fn mode(prefix: &str) -> Mode {
    // A completion marker inside a question is still a question (是否已下单).
    let prefix = prefix.trim_end();
    let before = prefix
        .strip_suffix("已经")
        .or_else(|| prefix.strip_suffix('已'))
        .unwrap_or(prefix)
        .trim_end();
    if [
        "不", "未", "没有", "没", "暂不", "尚未", "并非", "不再", "不予",
    ]
    .iter()
    .any(|w| before.ends_with(w))
    {
        Mode::Negative
    } else if [
        "待", "需", "要", "请", "建议", "提议", "是否", "有待", "拟", "计划", "待定",
    ]
    .iter()
    .any(|w| before.ends_with(w))
    {
        Mode::Open
    } else {
        Mode::Asserted
    }
}

// Match action and polarity together. A confirmation elsewhere in the same
// evidence must not license a completed order, approval or delivery.
fn actions(text: &str) -> BTreeSet<(&'static str, Mode)> {
    let mut result = BTreeSet::new();
    for word in [
        "确认", "决定", "批准", "同意", "完成", "下单", "发布", "发送", "通过", "采用", "验收",
    ] {
        for (i, _) in text.match_indices(word) {
            let before = text[..i].trim_end();
            let mut state = mode(before);
            if text[i + word.len()..]
                .trim_start()
                .starts_with(['?', '？', '吗'])
            {
                state = Mode::Open;
            }
            if state != Mode::Asserted
                || matches!(word, "确认" | "决定" | "批准" | "同意")
                || before.ends_with('已')
                || before.ends_with("已经")
            {
                result.insert((word, state));
            }
        }
    }
    result
}

fn inclusions(text: &str) -> Vec<(Mode, &str)> {
    let mut found = Vec::new();
    for term in ["含", "包括"] {
        for (i, _) in text.match_indices(term) {
            let before = text[..i].trim_end_matches(['包', '内']);
            let tail = text[i + term.len()..].trim_start_matches('有').trim_start();
            let target = tail
                .split([
                    '，', ',', '。', '；', ';', '|', '\n', '（', '）', '(', ')', '、', '：', '？',
                ])
                .next()
                .unwrap_or_default()
                .trim();
            found.push((mode(before), target));
        }
    }
    found
}

fn quantities_and_actions(output: &str, support: &str) -> bool {
    let values = quantities(support);
    quantities(output).into_iter().all(|(n, u)| {
        if u.is_empty() {
            values
                .range((n.clone(), "")..)
                .next()
                .is_some_and(|v| v.0 == n)
        } else {
            values.contains(&(n, u))
        }
    }) && actions(output).is_subset(&actions(support))
}

// Handover prose compresses multiple clauses into one line. Applying the
// writer's full inclusion/condition matching here rejects benign paraphrases.
pub(super) fn supported_brief(output: &str, support: &str) -> bool {
    quantities_and_actions(&facts(output), &facts(support))
}

fn compatible(output: &str, support: &str) -> bool {
    if !quantities_and_actions(output, support) {
        return false;
    }

    let included = inclusions(support);
    for (state, target) in inclusions(output) {
        if !included.iter().any(|(kind, object)| {
            *kind == state
                && (target == *object
                    || (!object.is_empty() && !target.is_empty() && object.ends_with(target)))
        }) {
            return false;
        }
    }
    // These are equivalence groups, not one document-wide positive/negative bit.
    for terms in [
        &["另计", "另加", "加收", "额外", "另收", "附加"][..],
        &[
            "更正",
            "改",
            "调整为",
            "变为",
            "口误",
            "说错",
            "修正",
            "纠正",
        ],
        &["撤回"],
        &["取消"],
        &["暂缓"],
        &["待核实"],
        &["未税"],
        &["尚未", "还没", "未", "没"],
        &["暂不", "不再", "不能", "无法"],
        &["至少", "不低于", "不少于", "下限"],
        &["最多", "不超过", "上限"],
    ] {
        if terms.iter().any(|t| output.contains(t)) && !terms.iter().any(|t| support.contains(t)) {
            return false;
        }
    }
    true
}

pub(super) fn supported(output: &str, support: &str) -> bool {
    let output = facts(output);
    let support = facts(support);
    if !compatible(&output, &support) {
        return false;
    }
    // When the source has explicit object labels, also check each named row
    // locally. Do not guess aliases or force a particular layout on prose.
    let mut rows = output.lines().filter(|line| line.starts_with('|'));
    // Bound additional scans of untrusted model text. Larger comparisons
    // require the caller's normal retry/recovery rather than unchecked rows.
    for row in rows.by_ref().take(256) {
        let Some((name, cells)) = row[1..].split_once('|') else {
            continue;
        };
        if name.is_empty() || !cells.contains(|c: char| c.is_ascii_digit()) && !cells.contains('含')
        {
            continue;
        }
        let local = support
            .split(['。', '；', ';', '\n', '、'])
            .filter(|s| s.contains(name))
            .collect::<Vec<_>>()
            .join("\n");
        if !local.is_empty() && !compatible(cells, &local) {
            return false;
        }
    }
    rows.next().is_none()
}
