"""
FinTrack AI assistant
=====================
Three layers, so the bot ALWAYS works:

  1. parse_action()  - understands commands like "add expense 500 groceries yesterday"
  2. LLM             - Claude (ANTHROPIC_API_KEY) or any OpenAI-compatible API
                       (OPENAI_API_KEY [+ OPENAI_BASE_URL]) answers using the user's real numbers
  3. local_answer()  - a built-in rule-based analyst that works with no key / no internet
"""
import json
import os
import re
from datetime import date, datetime, timedelta
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

MONTHS = ['January', 'February', 'March', 'April', 'May', 'June', 'July', 'August',
          'September', 'October', 'November', 'December']


# ── formatting ────────────────────────────────────────────────────────────────
def inr(n):
    n = round(float(n or 0))
    s, neg = str(abs(n)), n < 0
    if len(s) > 3:
        head = re.sub(r'(\d)(?=(\d\d)+$)', r'\1,', s[:-3])
        s = head + ',' + s[-3:]
    return ('-' if neg else '') + '₹' + s


def pct(n): return f'{float(n or 0):.1f}%'


# ── provider selection ────────────────────────────────────────────────────────
def provider_name():
    forced = os.environ.get('AI_PROVIDER', '').strip().lower()
    if forced in ('anthropic', 'openai', 'local'):
        if forced == 'anthropic' and os.environ.get('ANTHROPIC_API_KEY'): return 'anthropic'
        if forced == 'openai' and os.environ.get('OPENAI_API_KEY'): return 'openai'
        if forced == 'local': return 'local'
    if os.environ.get('ANTHROPIC_API_KEY'): return 'anthropic'
    if os.environ.get('OPENAI_API_KEY') or os.environ.get('XAI_API_KEY'): return 'openai'
    return 'local'


# ── 1. natural-language actions ───────────────────────────────────────────────
INV_TYPES = [('mutual fund', 'Mutual Fund'), ('stock', 'Stock'), ('share', 'Stock'), ('etf', 'ETF'),
             ('gold', 'Gold'), ('fixed deposit', 'Fixed Deposit'), (' fd', 'Fixed Deposit'), ('sip', 'SIP'),
             ('crypto', 'Crypto'), ('bitcoin', 'Crypto'), ('bond', 'Bonds'), ('ppf', 'PPF / NPS'),
             ('nps', 'PPF / NPS'), ('real estate', 'Real Estate')]

ACTION_RE = re.compile(
    r'^(?:please\s+|pls\s+|can you\s+|could you\s+)?'
    r'(?:(?:add|record|log|save|create|enter|insert)\s+(?:an?\s+|new\s+|my\s+)*|(?:i\s+(?:just\s+)?(?:have\s+)?)?(?=spent|paid|earned|received|invested|bought))'
    r'(expense|expenditure|income|investment|spent|paid|earned|received|invested|bought)\b(.*)$', re.I | re.S)


def _find_date(text):
    """Return (iso_date, text_without_date). Defaults to today."""
    low = text.lower()
    today = date.today()
    m = re.search(r'\b(\d{4})-(\d{1,2})-(\d{1,2})\b', low)
    if m:
        try:
            return date(int(m[1]), int(m[2]), int(m[3])).isoformat(), text.replace(m[0], ' ')
        except ValueError:
            pass
    m = re.search(r'\b(\d{1,2})[/-](\d{1,2})[/-](\d{4})\b', low)
    if m:
        try:
            return date(int(m[3]), int(m[2]), int(m[1])).isoformat(), text.replace(m[0], ' ')
        except ValueError:
            pass
    names = '|'.join(m_.lower() for m_ in MONTHS) + '|' + '|'.join(m_[:3].lower() for m_ in MONTHS)
    m = re.search(rf'\b(?:on\s+)?(\d{{1,2}})(?:st|nd|rd|th)?\s+({names})[a-z]*\.?(?:\s+(\d{{4}}))?\b', low)
    if m:
        mon = [x[:3].lower() for x in MONTHS].index(m[2][:3]) + 1
        try:
            return date(int(m[3] or today.year), mon, int(m[1])).isoformat(), text.replace(m[0], ' ') if m[0] in text else re.sub(re.escape(m[0]), ' ', text, flags=re.I)
        except ValueError:
            pass
    if 'yesterday' in low:
        return (today - timedelta(days=1)).isoformat(), re.sub('yesterday', ' ', text, flags=re.I)
    return today.isoformat(), re.sub(r'\btoday\b', ' ', text, flags=re.I)


def _find_amount(text):
    m = re.search(r'(?:₹|rs\.?|inr)?\s*(\d[\d,]*(?:\.\d+)?)\s*(k|thousand|lakhs?|lacs?|l|crores?|cr)?\b', text, re.I)
    if not m:
        return None, text
    n = float(m[1].replace(',', ''))
    unit = (m[2] or '').lower()
    if unit in ('k', 'thousand'): n *= 1_000
    elif unit.startswith(('lakh', 'lac')) or unit == 'l': n *= 100_000
    elif unit.startswith('cr'): n *= 10_000_000
    return n, text[:m.start()] + ' ' + text[m.end():]


ACRONYMS = {'hdfc', 'sbi', 'icici', 'etf', 'sip', 'fd', 'ppf', 'nps', 'lic', 'emi', 'wifi', 'axis', 'tcs', 'irctc', 'upi', 'gst', 'ipo'}


def _smart_title(label):
    if not label.islower():
        return label                      # user already typed their own capitalisation
    return ' '.join(w.upper() if w in ACRONYMS else w.capitalize() for w in label.split())


def parse_action(message):
    """'add expense 500 groceries' -> ('expenditure', {...}) or None if it isn't a command."""
    m = ACTION_RE.match(message.strip())
    if not m:
        return None
    verb, rest = m[1].lower(), m[2]
    kind = ('income' if verb in ('income', 'earned', 'received')
            else 'investments' if verb in ('investment', 'invested', 'bought') else 'expenditure')
    iso, rest = _find_date(rest)
    amount, rest = _find_amount(rest)
    if amount is None:
        return None
    rest = re.sub(r'\b(rupees|rs|inr|of|worth|amount|category|called|named|as|a|an|the|my)\b', ' ', rest, flags=re.I)
    rest = rest.strip()
    lm = re.search(r'\b(?:on|for|from|in|into|towards|at|to)\s+(\S.*)', rest, re.I)
    label = (lm[1] if lm else rest)
    label = re.sub(r'\b(on|for|from|in|into|towards|at|to)\b', ' ', label, flags=re.I)
    label = re.sub(r'[^\w &/\-\.\+]', ' ', label)
    label = re.sub(r'\s+', ' ', label).strip(' .-')
    if kind == 'income':
        return kind, {'source': _smart_title(label) or 'Income', 'amount': amount, 'date': iso}
    if kind == 'expenditure':
        return kind, {'category': _smart_title(label) or 'Miscellaneous', 'amount': amount, 'date': iso}
    itype = guess_investment_type(label)
    return kind, {'name': _smart_title(label) or 'New Investment', 'type': itype, 'invested_amt': amount,
                  'current_value': amount, 'date': iso}


def guess_investment_type(label):
    low = ' ' + str(label or '').lower()
    return next((t for k, t in INV_TYPES if k in low), 'Other')


def describe_action(kind, f):
    if kind == 'income':
        return f"✅ Added income of **{inr(f['amount'])}** from **{f['source']}** on {f['date']}. Your dashboard is updated."
    if kind == 'expenditure':
        return f"✅ Added expense of **{inr(f['amount'])}** under **{f['category']}** on {f['date']}. Your dashboard is updated."
    return (f"✅ Added investment **{f['name']}** ({f['type']}) of **{inr(f['invested_amt'])}** on {f['invest_date']}. "
            f"Current value is set to the same amount — edit it on the Investments page whenever it changes.")


# ── quick insights (shown on dashboard, no AI needed) ─────────────────────────
def quick_insights(d):
    out = []
    if not d.get('has_data'):
        return [{'tone': 'info', 'text': 'No data for this year yet. Add an entry or import a CSV to see insights.'}]
    sr, er = d['savings_rate'], d['expense_ratio']
    if d['total_income']:
        if sr >= 20: out.append({'tone': 'good', 'text': f'Savings rate is {pct(sr)} — above the commonly recommended 20%.'})
        elif sr >= 0: out.append({'tone': 'warn', 'text': f'Savings rate is {pct(sr)}. Aim for 20% or more to build a stronger cushion.'})
        else: out.append({'tone': 'bad', 'text': f'You spent and invested {inr(-d["savings"])} more than you earned this year.'})
    if d['by_category']:
        top, amt = next(iter(d['by_category'].items()))
        share = amt / d['total_expense'] * 100 if d['total_expense'] else 0
        out.append({'tone': 'info', 'text': f'{top} is your biggest expense: {inr(amt)} ({pct(share)} of spending).'})
    mb = d['monthly_breakdown']
    am = [m for m in MONTHS if mb[m]['expense']]
    if am:
        hi = max(am, key=lambda m: mb[m]['expense'])
        out.append({'tone': 'info', 'text': f'{hi} was your costliest month at {inr(mb[hi]["expense"])}.'})
    deficit = [m for m in MONTHS if mb[m]['income'] and mb[m]['savings'] < 0]
    if deficit:
        out.append({'tone': 'warn', 'text': f'Outflow beat income in: {", ".join(x[:3] for x in deficit)}.'})
    if d['total_invested']:
        out.append({'tone': 'good' if d['investment_profit'] >= 0 else 'bad',
                    'text': f'Portfolio is {"up" if d["investment_profit"] >= 0 else "down"} {inr(abs(d["investment_profit"]))} ({pct(d["investment_growth_rate"])}) on {inr(d["total_invested"])} invested.'})
    return out[:5]


# ── 2. LLM call ───────────────────────────────────────────────────────────────
SYSTEM = (
    "You are FinTrack AI, a friendly, careful personal-finance assistant inside a budgeting web app. "
    "Answer ONLY using the user's data below plus general financial knowledge. Currency is Indian rupees (₹). "
    "Be concise (under 170 words), use short bullets or **bold** for key numbers, quote real figures from the data, "
    "and never invent numbers that are not in the data. If data is missing, say so and tell them how to add it. "
    "Give practical, educational guidance - not guaranteed or regulated financial advice. "
    "Tell the user they can add records by typing e.g. 'add expense 500 groceries yesterday'.\n\nUSER DATA:\n"
)


def build_context(d, name):
    mb = d['monthly_breakdown']
    ctx = {
        'user': name, 'year': d['year'],
        'totals': {k: d[k] for k in ('total_income', 'total_expense', 'total_invested', 'total_current_value',
                                      'investment_profit', 'savings', 'net_worth')},
        'ratios_pct': {k: d[k] for k in ('savings_rate', 'expense_ratio', 'investment_rate', 'investment_growth_rate')},
        'monthly': {m: mb[m] for m in MONTHS if any(mb[m][k] for k in ('income', 'expense', 'investment'))},
        'expense_by_category': dict(list(d['by_category'].items())[:20]),
        'holdings': [{k: h[k] for k in ('name', 'type', 'invested_amt', 'current_value', 'return_pct', 'invest_date')}
                     for h in d.get('holdings', [])[:25]],
    }
    return json.dumps(ctx, ensure_ascii=False)


def _post(url, headers, payload, timeout=30):
    req = Request(url, data=json.dumps(payload).encode(), headers={'Content-Type': 'application/json', **headers})
    with urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode())


def call_llm(provider, message, d, name, history):
    msgs = []
    for h in history[-8:]:
        if isinstance(h, dict) and h.get('role') in ('user', 'assistant') and isinstance(h.get('content'), str):
            msgs.append({'role': h['role'], 'content': h['content'][:1500]})
    msgs.append({'role': 'user', 'content': message})
    while msgs and msgs[0]['role'] != 'user': msgs.pop(0)
    system = SYSTEM + build_context(d, name)
    if provider == 'anthropic':
        res = _post(os.environ.get('ANTHROPIC_BASE_URL', 'https://api.anthropic.com').rstrip('/') + '/v1/messages',
                    {'x-api-key': os.environ['ANTHROPIC_API_KEY'], 'anthropic-version': '2023-06-01'},
                    {'model': os.environ.get('AI_MODEL', 'claude-sonnet-5-5'), 'max_tokens': 700,
                     'system': system, 'messages': msgs})
        return ''.join(b.get('text', '') for b in res.get('content', []) if b.get('type') == 'text').strip()
    base = os.environ.get('OPENAI_BASE_URL', 'https://api.openai.com/v1').rstrip('/')
    key = os.environ.get('OPENAI_API_KEY') or os.environ.get('XAI_API_KEY')
    res = _post(f'{base}/chat/completions', {'Authorization': f'Bearer {key}'},
                {'model': os.environ.get('AI_MODEL', 'gpt-4o-mini'), 'temperature': 0.3, 'max_tokens': 700,
                 'messages': [{'role': 'system', 'content': system}] + msgs})
    return res['choices'][0]['message']['content'].strip()


def answer(message, d, name, history):
    provider = provider_name()
    if provider != 'local':
        try:
            text = call_llm(provider, message, d, name, history)
            if text:
                return {'reply': text, 'source': provider}
        except (HTTPError, URLError, TimeoutError, KeyError, ValueError, OSError) as e:
            reply = local_answer(message, d, name)
            return {'reply': reply, 'source': 'local', 'warning': f'AI service unreachable ({type(e).__name__}); answered by the built-in assistant.'}
    return {'reply': local_answer(message, d, name), 'source': 'local'}


# ── 3. local analyst ──────────────────────────────────────────────────────────
def _month_in(msg):
    low = msg.lower()
    for i, m in enumerate(MONTHS):
        if m == 'May':
            if re.search(r'\b(in|for|during|of|on)\s+may\b', low): return m
        elif m.lower() in low: return m
    for i, m in enumerate(MONTHS):
        if re.search(rf'\b(in|for|during|of|on)\s+{m[:3].lower()}\b', low): return m
    return None


def _category_in(msg, cats):
    low, best = msg.lower(), (0, None)
    for c in cats:
        words = [w for w in re.split(r'[^a-z]+', c.lower()) if len(w) > 2 and w not in ('and', 'bill', 'bills', 'the', 'expenses', 'expense', 'other', 'total')]
        score = len(c) if c.lower() in low else max((len(w) for w in words if w in low or (len(w) > 4 and w[:5] in low)), default=0)
        if score > best[0]: best = (score, c)
    return best[1]


def local_answer(message, d, name='there'):
    low = message.lower().strip()
    first = (name or 'there').split()[0]
    year = d['year']
    if re.match(r'^(hi|hello|hey|hii|namaste|good (morning|evening|afternoon))\b', low):
        return (f"Hi {first}! 👋 I can analyse your {year} numbers, explain where your money goes, suggest ways to save, "
                f"and even add entries for you. Try: *\"Where can I save more?\"*, *\"How much did I spend on groceries?\"* "
                f"or *\"add expense 450 coffee yesterday\"*.")
    if re.search(r'\b(thanks|thank you|thx|great|awesome)\b', low) and len(low) < 40:
        return "You're welcome! Ask me anything else about your money anytime. 😊"
    if re.search(r'\b(help|what can you do|how do you work|commands?)\b', low):
        return ("I can help with:\n• **Summaries** – “How am I doing?”\n• **Spending** – “Top expenses”, “Spent on rent?”, “Expenses in March”\n"
                "• **Saving tips** – “How can I save more?”\n• **Investments** – “How is my portfolio doing?”\n"
                "• **Goals** – “How long to save ₹2 lakh?”\n• **Add data** – “add income 50000 freelance”, “add expense 300 chai yesterday”, “I invested 10000 in Nifty ETF”")
    if not d['has_data']:
        return (f"I don't see any data for {year} yet. Add income, expenses or investments (or import a CSV from the **Data** page) "
                f"and I'll analyse it. You can also tell me: *add expense 500 groceries*.")

    mb, cats = d['monthly_breakdown'], d['by_category']
    inc, exp, inv = d['total_income'], d['total_expense'], d['total_invested']
    active = d['active_months'] or MONTHS
    n_act = max(len(active), 1)
    cat = _category_in(low, cats) if cats else None
    month = _month_in(low)

    # savings goal
    gm = re.search(r'(\d[\d,]*(?:\.\d+)?)\s*(k|lakhs?|lacs?|l|crores?|cr)?', low)
    if re.search(r'\b(goal|how long|how many months|how soon|afford|reach|target)\b', low) and gm:
        amt = float(gm[1].replace(',', ''))
        u = (gm[2] or '').lower()
        amt *= 1000 if u == 'k' else 100000 if u.startswith(('lakh', 'lac')) or u == 'l' else 10000000 if u.startswith('cr') else 1
        monthly = d['savings'] / n_act
        if amt >= 1000:
            if monthly <= 0:
                return (f"To reach {inr(amt)} you need a positive monthly surplus, but you're currently at {inr(monthly)}/month. "
                        f"Cutting {inr(abs(monthly) + amt / 24)} a month from spending would get you there in about 2 years.")
            months = amt / monthly
            return (f"At your average surplus of **{inr(monthly)}/month**, you'd reach **{inr(amt)}** in about **{months:.0f} months** "
                    f"({months / 12:.1f} years). Saving 20% more each month would cut that to ~{amt / (monthly * 1.2):.0f} months.")

    # a specific category
    if cat and re.search(r'\b(spend|spent|cost|how much|total|pay|paid|expens|on)\b', low) and not month:
        amt = cats[cat]
        share = amt / exp * 100 if exp else 0
        return (f"You spent **{inr(amt)}** on **{cat}** in {year} — {pct(share)} of all expenses, "
                f"about **{inr(amt / n_act)}/month**.")
    if month:
        m = mb[month]
        if not any(m[k] for k in ('income', 'expense', 'investment')):
            return f"I have no records for {month} {year}. Add some or switch the year at the top."
        txt = (f"**{month} {year}:** income {inr(m['income'])}, expenses {inr(m['expense'])}, invested {inr(m['investment'])} "
               f"→ {'surplus' if m['savings'] >= 0 else 'shortfall'} of **{inr(abs(m['savings']))}**.")
        if cat: txt += ' (Open the Expenses page and filter by month to see the exact ' + cat + ' entries.)'
        return txt

    if re.search(r'\b(reduce|cut|lower|save more|saving tips|where can i save|spend less|budget|improve|advice|suggest|tips?)\b', low):
        tips = []
        sr = d['savings_rate']
        tips.append(f"Your savings rate is **{pct(sr)}**" + (" — healthy 👍" if sr >= 20 else " — the 50/30/20 rule suggests aiming for 20%+."))
        flex = [(c, a) for c, a in cats.items() if re.search(r'dining|shopping|entertain|travel|misc|subscription|fuel|food|out', c.lower())]
        top = flex[:3] or list(cats.items())[:3]
        if top:
            tips.append('Biggest flexible spends: ' + ', '.join(f'**{c}** ({inr(a)})' for c, a in top) +
                        f". Trimming each by 15% would free ~**{inr(sum(a for _, a in top) * 0.15)}** a year.")
        if inc:
            tips.append(f"50/30/20 check: expenses are **{pct(d['expense_ratio'])}** of income (needs+wants target ≤80%), investing **{pct(d['investment_rate'])}** (target ≥20% savings+investing).")
        if d['savings'] < 0: tips.append("You're spending more than you earn — start by capping your top category.")
        return '\n'.join('• ' + t for t in tips)

    if re.search(r'\b(invest|portfolio|return|mutual|stock|sip|etf|gold|holding|fd|profit)\b', low):
        if not inv: return "You have no investments recorded for this year. Add one on the Investments page, or say *“invested 10000 in Nifty ETF”*."
        h = d.get('holdings', [])
        best = max(h, key=lambda x: x['return_pct']) if h else None
        worst = min(h, key=lambda x: x['return_pct']) if h else None
        types = {}
        for x in h: types[x['type']] = types.get(x['type'], 0) + x['invested_amt']
        mix = ', '.join(f'{t} {inr(v)}' for t, v in sorted(types.items(), key=lambda kv: -kv[1])[:4])
        txt = (f"You invested **{inr(inv)}**, now worth **{inr(d['total_current_value'])}** → "
               f"**{inr(d['investment_profit'])}** ({pct(d['investment_growth_rate'])}).")
        if best and worst: txt += f"\n• Best: **{best['name']}** ({pct(best['return_pct'])})\n• Weakest: **{worst['name']}** ({pct(worst['return_pct'])})"
        if mix: txt += f"\n• Mix: {mix}"
        if len(types) < 3: txt += "\n• Consider spreading across more asset types for diversification."
        return txt

    if re.search(r'\b(net worth|networth)\b', low):
        return f"Your estimated net worth for {year} is **{inr(d['net_worth'])}** (savings {inr(d['savings'])} + portfolio value {inr(d['total_current_value'])})."

    if re.search(r'\b(income|salary|earn|earning|earned)\b', low):
        mi = [m for m in MONTHS if mb[m]['income']]
        hi = max(mi, key=lambda m: mb[m]['income']); lo = min(mi, key=lambda m: mb[m]['income'])
        return (f"Total income in {year}: **{inr(inc)}** (avg {inr(inc / len(mi))}/month). Highest: **{hi}** ({inr(mb[hi]['income'])}), "
                f"lowest: **{lo}** ({inr(mb[lo]['income'])}).")

    if re.search(r'\b(top|biggest|highest|largest|most|expens|spend|spent|spending|categor)', low):
        if not cats: return "No expenses recorded for this year yet."
        lines = [f"• **{c}** — {inr(a)} ({pct(a / exp * 100)})" for c, a in list(cats.items())[:5]]
        return f"You spent **{inr(exp)}** in {year} ({pct(d['expense_ratio'])} of income). Top categories:\n" + '\n'.join(lines)

    if re.search(r'\b(trend|compare|month|monthly|pattern)\b', low):
        am = [m for m in MONTHS if mb[m]['expense']]
        if len(am) >= 2:
            half = len(am) // 2
            a = sum(mb[m]['expense'] for m in am[:half]) / half
            b = sum(mb[m]['expense'] for m in am[half:]) / (len(am) - half)
            ch = (b - a) / a * 100 if a else 0
            return (f"Average monthly spending moved from {inr(a)} to {inr(b)} between the first and second half of your data "
                    f"({'+' if ch >= 0 else ''}{ch:.1f}%). Highest month: **{max(am, key=lambda m: mb[m]['expense'])}**, lowest: **{min(am, key=lambda m: mb[m]['expense'])}**.")

    # default: overview
    insights = quick_insights(d)
    return (f"Here's your {year} snapshot, {first}:\n• Income **{inr(inc)}**\n• Expenses **{inr(exp)}** ({pct(d['expense_ratio'])})\n"
            f"• Invested **{inr(inv)}**\n• Surplus **{inr(d['savings'])}** (savings rate {pct(d['savings_rate'])})\n"
            f"• Net worth **{inr(d['net_worth'])}**\n\n" + (insights[0]['text'] if insights else '') +
            "\n\nAsk me about a category, a month, saving tips or your portfolio.")
