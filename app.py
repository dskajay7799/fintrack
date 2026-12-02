"""
================================================================================
  FINTRACK — Personal Finance Management System  (Flask + SQLite)
================================================================================
  Same project, same database (instance/finance.db), same tables & API routes
  as before.  What's new:

    * Dynamic data   - add / edit / delete income, expenses & investments with
                       ANY category, source, type, date or year.
    * Dynamic output - every chart, KPI and insight is recomputed from whatever
                       is in the database (years list is built from your data).
    * Import/Export  - upload a CSV (flexible column names) or download your data.
    * AI assistant   - /api/chat  (Claude / OpenAI-compatible / built-in local bot)
    * Serves the website itself, so one command runs everything:  python app.py
================================================================================
"""
import csv
import io
import math
import os
import random
import re
from datetime import datetime, date, timedelta
from functools import wraps

from flask import Flask, request, jsonify, session, send_from_directory, Response
from flask_cors import CORS
from flask_sqlalchemy import SQLAlchemy
from werkzeug.security import generate_password_hash, check_password_hash

try:  # optional: read settings from a .env file
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

import ai_bot

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
STATIC_DIR = os.path.join(BASE_DIR, 'static')

# ── 1. CONFIGURATION ──────────────────────────────────────────────────────────
app = Flask(__name__, static_folder=STATIC_DIR, static_url_path='/static')
app.config['SECRET_KEY'] = os.environ.get('SECRET_KEY', 'fintrack-dev-secret-change-me')
db_url = os.environ.get('DATABASE_URL', 'sqlite:///finance.db')   # -> instance/finance.db
if db_url.startswith('postgres://'):
    db_url = db_url.replace('postgres://', 'postgresql://', 1)
app.config['SQLALCHEMY_DATABASE_URI'] = db_url
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
app.config['PERMANENT_SESSION_LIFETIME'] = timedelta(days=30)
app.config['SESSION_COOKIE_HTTPONLY'] = True
app.config['SESSION_COOKIE_SAMESITE'] = os.environ.get('SESSION_COOKIE_SAMESITE', 'Lax')
app.config['SESSION_COOKIE_SECURE'] = os.environ.get('SESSION_COOKIE_SECURE', 'false').lower() == 'true'
app.config['MAX_CONTENT_LENGTH'] = 5 * 1024 * 1024   # 5 MB upload limit

CORS(app, supports_credentials=True, origins=os.environ.get('CORS_ORIGINS', '*'))
db = SQLAlchemy(app)

MONTHS = ['January', 'February', 'March', 'April', 'May', 'June',
          'July', 'August', 'September', 'October', 'November', 'December']


# ── 2. DATABASE MODELS (unchanged table/column names -> old finance.db works) ─
class User(db.Model):
    __tablename__ = 'users'
    id = db.Column(db.Integer, primary_key=True)
    full_name = db.Column(db.String(120), nullable=False)
    email = db.Column(db.String(120), unique=True, nullable=False)
    password_hash = db.Column(db.String(256), nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    def set_password(self, pw): self.password_hash = generate_password_hash(pw)
    def check_password(self, pw): return check_password_hash(self.password_hash, pw)
    def to_dict(self): return {'id': self.id, 'full_name': self.full_name, 'email': self.email}


class Income(db.Model):
    __tablename__ = 'income'
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False)
    month = db.Column(db.String(20), nullable=False)
    year = db.Column(db.Integer, nullable=False)
    amount = db.Column(db.Float, nullable=False)
    source = db.Column(db.String(100), default='Salary')
    date = db.Column(db.String(20), nullable=False)
    growth_pct = db.Column(db.Float, default=0.0)

    def to_dict(self):
        return {'id': self.id, 'month': self.month, 'year': self.year, 'amount': self.amount,
                'source': self.source, 'date': self.date, 'growth_pct': self.growth_pct or 0}


class Expenditure(db.Model):
    __tablename__ = 'expenditure'
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False)
    month = db.Column(db.String(20), nullable=False)
    year = db.Column(db.Integer, nullable=False)
    category = db.Column(db.String(100), nullable=False)
    amount = db.Column(db.Float, nullable=False)
    date = db.Column(db.String(20), nullable=False)

    def to_dict(self):
        return {'id': self.id, 'month': self.month, 'year': self.year,
                'category': self.category, 'amount': self.amount, 'date': self.date}


class Investment(db.Model):
    __tablename__ = 'investments'
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False)
    name = db.Column(db.String(150), nullable=False)
    type = db.Column(db.String(50), nullable=False)
    invested_amt = db.Column(db.Float, nullable=False)
    current_value = db.Column(db.Float, nullable=False)
    invest_date = db.Column(db.String(20), nullable=False)
    month = db.Column(db.String(20), nullable=False)
    year = db.Column(db.Integer, nullable=False)

    @property
    def profit_loss(self): return round(self.current_value - self.invested_amt, 2)

    @property
    def return_pct(self):
        return round(self.profit_loss / self.invested_amt * 100, 2) if self.invested_amt else 0

    def to_dict(self):
        return {'id': self.id, 'name': self.name, 'type': self.type,
                'invested_amt': self.invested_amt, 'current_value': self.current_value,
                'invest_date': self.invest_date, 'month': self.month, 'year': self.year,
                'profit_loss': self.profit_loss, 'return_pct': self.return_pct}


KINDS = {'income': Income, 'expenditure': Expenditure, 'investments': Investment}


# ── 3. SAMPLE DATA (same generator as the original project) ───────────────────
EXPENSE_CATEGORIES = {
    'Rent': (18000, 18000), 'Groceries': (4000, 6000), 'Electricity Bill': (1200, 2200),
    'Water Bill': (300, 600), 'Internet/WiFi': (800, 1200), 'Mobile Recharge': (399, 799),
    'Fuel': (2000, 4000), 'Transportation': (800, 1800), 'Dining Out': (1500, 4000),
    'Shopping': (2000, 8000), 'Entertainment': (500, 2500), 'Medical Expenses': (500, 3000),
    'Insurance': (2500, 2500), 'Education': (0, 2000), 'Travel': (0, 12000),
    'Miscellaneous': (500, 2000),
}
INVESTMENTS_TEMPLATE = [
    ('Axis Bluechip Fund', 'Mutual Fund', 15000, 1.18), ('HDFC Nifty 50 ETF', 'ETF', 20000, 1.22),
    ('Reliance Industries', 'Stock', 25000, 1.31), ('Infosys Ltd', 'Stock', 18000, 1.09),
    ('SBI Gold Fund', 'Gold', 10000, 1.14), ('ICICI Bank FD', 'Fixed Deposit', 50000, 1.073),
    ('Mirae Asset ELSS', 'Mutual Fund', 12000, 1.26), ('Zerodha Nifty SIP', 'SIP', 5000, 1.19),
    ('Parag Parikh Flexi Cap', 'Mutual Fund', 8000, 1.33), ('Tata Digital India Fund', 'Mutual Fund', 10000, 1.41),
]


def generate_sample_data(user_id, year=2024):
    """12 months of realistic income, expenses and investments (as in the original app)."""
    base_salary = 85000.0
    for i, month_name in enumerate(MONTHS):
        growth = round(random.uniform(-1.5, 4.5), 2)
        if i > 0:
            base_salary *= (1 + growth / 100)
        db.session.add(Income(user_id=user_id, month=month_name, year=year,
                              amount=round(base_salary + random.uniform(-2000, 2000), 2),
                              source='Monthly Salary', date=f'{year}-{i+1:02d}-01',
                              growth_pct=growth if i > 0 else 0.0))
        for cat, (lo, hi) in EXPENSE_CATEGORIES.items():
            if lo == 0 and random.random() < 0.4:
                continue
            db.session.add(Expenditure(user_id=user_id, month=month_name, year=year, category=cat,
                                       amount=round(random.uniform(lo, hi), 2),
                                       date=f'{year}-{i+1:02d}-{random.randint(1, 28):02d}'))
        for name, typ, base_inv, mult in random.sample(INVESTMENTS_TEMPLATE, k=random.randint(2, 4)):
            invested = round(base_inv + random.uniform(-2000, 3000), 2)
            factor = 1 + (mult - 1) * ((12 - i) / 12)
            db.session.add(Investment(user_id=user_id, name=name, type=typ, invested_amt=invested,
                                      current_value=round(invested * factor, 2),
                                      invest_date=f'{year}-{i+1:02d}-{random.randint(1, 20):02d}',
                                      month=month_name, year=year))
    db.session.commit()


def init_db():
    with app.app_context():
        db.create_all()
        if not User.query.filter_by(email='demo@fintrack.com').first():
            demo = User(full_name='Arjun Sharma', email='demo@fintrack.com')
            demo.set_password('Demo@1234')
            db.session.add(demo)
            db.session.commit()
            generate_sample_data(demo.id)
            print('Database initialised. Demo login: demo@fintrack.com / Demo@1234')


# ── 4. HELPERS ────────────────────────────────────────────────────────────────
def current_user():
    uid = session.get('user_id')
    return db.session.get(User, uid) if uid else None


def login_required(fn):
    @wraps(fn)
    def wrapped(*a, **kw):
        if not current_user():
            return jsonify({'error': 'Not authenticated'}), 401
        return fn(*a, **kw)
    return wrapped


def body():
    return request.get_json(silent=True) or {}


DATE_FORMATS = ['%Y-%m-%d', '%d-%m-%Y', '%d/%m/%Y', '%Y/%m/%d', '%d.%m.%Y', '%m/%d/%Y',
                '%d %b %Y', '%d %B %Y', '%b %d, %Y', '%B %d, %Y', '%b %d %Y', '%d-%b-%Y',
                '%d-%b-%y', '%d/%m/%y', '%Y-%m', '%b %Y', '%B %Y']


def parse_date(value):
    """Accepts many date styles and returns 'YYYY-MM-DD' (or None)."""
    if value is None:
        return None
    if isinstance(value, (datetime, date)):
        return value.strftime('%Y-%m-%d')
    s = str(value).strip()
    if not s:
        return None
    s = s.split('T')[0] if re.match(r'^\d{4}-\d{2}-\d{2}T', s) else s
    s = s.split(' ')[0] if re.match(r'^\d{4}-\d{2}-\d{2} \d', s) else s
    for f in DATE_FORMATS:
        try:
            return datetime.strptime(s, f).strftime('%Y-%m-%d')
        except ValueError:
            continue
    return None


def parse_amount(value):
    """'₹ 12,500.50' -> 12500.5 ; '(500)' -> 500 ; returns None when invalid."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        n = float(value)
    else:
        s = re.sub(r'[₹$€£\s,]|Rs\.?|INR', '', str(value), flags=re.I).strip('()')
        if s in ('', '-'):
            return None
        try:
            n = float(s)
        except ValueError:
            return None
    return None if (math.isnan(n) or math.isinf(n)) else n


def clean_text(v, default='', limit=100):
    return (str(v).strip() if v is not None else default)[:limit]


def build_fields(kind, data):
    """Validate + normalise a payload for one record. Returns (fields, error)."""
    if kind == 'income':
        d = parse_date(data.get('date'))
        amt = parse_amount(data.get('amount'))
        if not d: return None, 'Please enter a valid date.'
        if amt is None or amt < 0: return None, 'Amount must be a valid non-negative number.'
        dt = datetime.strptime(d, '%Y-%m-%d')
        return {'source': clean_text(data.get('source'), 'Salary') or 'Salary', 'amount': amt,
                'date': d, 'month': MONTHS[dt.month - 1], 'year': dt.year}, None
    if kind == 'expenditure':
        d = parse_date(data.get('date'))
        amt = parse_amount(data.get('amount'))
        cat = clean_text(data.get('category'))
        if not cat: return None, 'Category is required.'
        if not d: return None, 'Please enter a valid date.'
        if amt is None or amt < 0: return None, 'Amount must be a valid non-negative number.'
        dt = datetime.strptime(d, '%Y-%m-%d')
        return {'category': cat, 'amount': amt, 'date': d,
                'month': MONTHS[dt.month - 1], 'year': dt.year}, None
    # investments
    d = parse_date(data.get('invest_date') or data.get('date'))
    inv = parse_amount(data.get('invested_amt'))
    cur_raw = data.get('current_value')
    cur = parse_amount(cur_raw) if cur_raw not in (None, '') else inv
    name = clean_text(data.get('name'), limit=150)
    if not name: return None, 'Investment name is required.'
    if not d: return None, 'Please enter a valid date.'
    if inv is None or inv < 0: return None, 'Invested amount must be a valid non-negative number.'
    if cur is None or cur < 0: return None, 'Current value must be a valid non-negative number.'
    dt = datetime.strptime(d, '%Y-%m-%d')
    return {'name': name, 'type': clean_text(data.get('type'), 'Other', 50) or 'Other',
            'invested_amt': inv, 'current_value': cur, 'invest_date': d,
            'month': MONTHS[dt.month - 1], 'year': dt.year}, None


def r2(x): return round(x, 2)


def user_years(uid):
    ys = set()
    for M in KINDS.values():
        ys.update(y for (y,) in db.session.query(M.year).filter_by(user_id=uid).distinct())
    return sorted(ys)


def pick_year(uid):
    """Year from ?year=, otherwise the latest year that has data."""
    y = request.args.get('year', type=int)
    if y:
        return y
    ys = user_years(uid)
    return ys[-1] if ys else datetime.now().year


def month_filter(q, model):
    m = request.args.get('month')
    if m and m in MONTHS:
        q = q.filter(model.month == m)
    return q


# ── 5. AUTH ROUTES ────────────────────────────────────────────────────────────
@app.post('/api/signup')
def signup():
    d = body()
    name, email, pw = clean_text(d.get('full_name'), limit=120), clean_text(d.get('email'), limit=120).lower(), d.get('password', '')
    if not all([name, email, pw]): return jsonify({'error': 'All fields are required'}), 400
    if not re.match(r'^[^@\s]+@[^@\s]+$', email): return jsonify({'error': 'Enter a valid email address'}), 400
    if len(pw) < 6: return jsonify({'error': 'Password must be at least 6 characters'}), 400
    if User.query.filter_by(email=email).first(): return jsonify({'error': 'Email already registered'}), 409
    user = User(full_name=name, email=email)
    user.set_password(pw)
    db.session.add(user)
    db.session.commit()
    if d.get('with_sample_data', True):          # same behaviour as the old app
        generate_sample_data(user.id)
    session.permanent = True
    session['user_id'] = user.id
    return jsonify({'message': 'Account created successfully', 'user': user.to_dict()}), 201


@app.post('/api/login')
def login():
    d = body()
    user = User.query.filter_by(email=clean_text(d.get('email'), limit=120).lower()).first()
    if not user or not user.check_password(d.get('password', '')):
        return jsonify({'error': 'Invalid email or password'}), 401
    session.permanent = True
    session['user_id'] = user.id
    return jsonify({'message': 'Login successful', 'user': user.to_dict()})


@app.post('/api/logout')
def logout():
    session.clear()
    return jsonify({'message': 'Logged out successfully'})


@app.get('/api/me')
def me():
    u = current_user()
    return (jsonify({'user': u.to_dict()}), 200) if u else (jsonify({'error': 'Not authenticated'}), 401)


# ── 6. DYNAMIC META (years, categories, types for autocomplete) ───────────────
@app.get('/api/years')
@login_required
def years():
    uid = current_user().id
    ys = user_years(uid)
    this_year = datetime.now().year
    shown = sorted(set(ys) | {this_year})
    return jsonify({'years': shown, 'default': ys[-1] if ys else this_year})


@app.get('/api/meta')
@login_required
def meta():
    uid = current_user().id
    col = lambda M, c: sorted({v for (v,) in db.session.query(getattr(M, c)).filter_by(user_id=uid).distinct() if v})
    return jsonify({
        'expense_categories': sorted(set(col(Expenditure, 'category')) | {'Rent', 'Groceries', 'Utilities', 'Transportation', 'Dining Out', 'Shopping', 'Healthcare', 'Entertainment', 'Education', 'Travel', 'Insurance'}),
        'income_sources': sorted(set(col(Income, 'source')) | {'Salary', 'Freelance', 'Bonus', 'Business', 'Interest', 'Rental Income'}),
        'investment_types': sorted(set(col(Investment, 'type')) | {'Mutual Fund', 'Stock', 'ETF', 'Gold', 'Fixed Deposit', 'SIP', 'Crypto', 'Real Estate', 'Bonds', 'PPF / NPS'}),
    })


# ── 7. DATA ROUTES (list + add + edit + delete) ───────────────────────────────
def income_growth_map(uid):
    """Month-over-month growth (%) of total income, recomputed from live data."""
    totals = {}
    for r in Income.query.filter_by(user_id=uid).all():
        k = (r.year, MONTHS.index(r.month)) if r.month in MONTHS else None
        if k: totals[k] = totals.get(k, 0) + r.amount
    keys, out = sorted(totals), {}
    for i, k in enumerate(keys):
        prev = totals[keys[i - 1]] if i else 0
        out[k] = r2((totals[k] - prev) / prev * 100) if prev else 0.0
    return out


@app.get('/api/income')
@login_required
def get_income():
    uid, year = current_user().id, None
    year = pick_year(uid)
    q = month_filter(Income.query.filter_by(user_id=uid, year=year), Income)
    recs = q.order_by(Income.date, Income.id).all()
    growth, seen, data = income_growth_map(uid), set(), []
    for r in recs:
        d = r.to_dict()
        k = (r.year, MONTHS.index(r.month))
        d['growth_pct'] = growth.get(k, 0) if k not in seen else 0   # show once per month
        seen.add(k)
        data.append(d)
    by_month = {}
    for r in recs: by_month[r.month] = by_month.get(r.month, 0) + r.amount
    amounts = list(by_month.values())
    hi = max(by_month, key=by_month.get) if by_month else ''
    lo = min(by_month, key=by_month.get) if by_month else ''
    by_source = {}
    for r in recs: by_source[r.source] = r2(by_source.get(r.source, 0) + r.amount)
    return jsonify({'year': year, 'records': data, 'summary': {
        'total': r2(sum(amounts)), 'average': r2(sum(amounts) / len(amounts)) if amounts else 0,
        'highest': r2(max(amounts)) if amounts else 0, 'lowest': r2(min(amounts)) if amounts else 0,
        'highest_month': hi, 'lowest_month': lo, 'count': len(recs), 'by_source': by_source,
        'by_month': {m: r2(v) for m, v in by_month.items()}}})


@app.get('/api/expenditure')
@login_required
def get_expenditure():
    uid = current_user().id
    year = pick_year(uid)
    recs = month_filter(Expenditure.query.filter_by(user_id=uid, year=year), Expenditure)\
        .order_by(Expenditure.date, Expenditure.id).all()
    cats, by_month = {}, {}
    for r in recs:
        cats[r.category] = r2(cats.get(r.category, 0) + r.amount)
        by_month[r.month] = r2(by_month.get(r.month, 0) + r.amount)
    total = r2(sum(cats.values()))
    active = max(len(by_month), 1)
    return jsonify({'year': year, 'records': [r.to_dict() for r in recs], 'summary': {
        'total': total, 'by_category': cats, 'by_month': by_month, 'months_active': len(by_month),
        'avg_per_month': r2(total / active) if by_month else 0, 'count': len(recs),
        'top_category': max(cats, key=cats.get) if cats else ''}})


@app.get('/api/investments')
@login_required
def get_investments():
    uid = current_user().id
    year = pick_year(uid)
    recs = month_filter(Investment.query.filter_by(user_id=uid, year=year), Investment)\
        .order_by(Investment.invest_date, Investment.id).all()
    data = [r.to_dict() for r in recs]
    inv = r2(sum(r['invested_amt'] for r in data))
    cur = r2(sum(r['current_value'] for r in data))
    by_type, by_month = {}, {}
    for r in data:
        t = by_type.setdefault(r['type'], {'invested': 0, 'current': 0})
        t['invested'] = r2(t['invested'] + r['invested_amt'])
        t['current'] = r2(t['current'] + r['current_value'])
        by_month[r['month']] = r2(by_month.get(r['month'], 0) + r['invested_amt'])
    best = max(data, key=lambda x: x['return_pct']) if data else None
    worst = min(data, key=lambda x: x['return_pct']) if data else None
    return jsonify({'year': year, 'records': data, 'summary': {
        'total_invested': inv, 'total_current': cur, 'total_profit': r2(cur - inv),
        'total_return_pct': r2((cur - inv) / inv * 100) if inv else 0, 'by_type': by_type,
        'by_month': by_month, 'count': len(data),
        'best': best and {'name': best['name'], 'return_pct': best['return_pct']},
        'worst': worst and {'name': worst['name'], 'return_pct': worst['return_pct']}}})


def make_crud(kind):
    Model = KINDS[kind]

    @login_required
    def create():
        fields, err = build_fields(kind, body())
        if err: return jsonify({'error': err}), 400
        item = Model(user_id=current_user().id, **fields)
        db.session.add(item)
        db.session.commit()
        return jsonify({'record': item.to_dict()}), 201

    @login_required
    def update(rid):
        item = Model.query.filter_by(id=rid, user_id=current_user().id).first()
        if not item: return jsonify({'error': 'Record not found'}), 404
        fields, err = build_fields(kind, body())
        if err: return jsonify({'error': err}), 400
        for k, v in fields.items(): setattr(item, k, v)
        db.session.commit()
        return jsonify({'record': item.to_dict()})

    @login_required
    def delete(rid):
        item = Model.query.filter_by(id=rid, user_id=current_user().id).first()
        if not item: return jsonify({'error': 'Record not found'}), 404
        db.session.delete(item)
        db.session.commit()
        return jsonify({'message': 'Deleted'})

    create.__name__, update.__name__, delete.__name__ = f'create_{kind}', f'update_{kind}', f'delete_{kind}'
    app.add_url_rule(f'/api/{kind}', view_func=create, methods=['POST'])
    app.add_url_rule(f'/api/{kind}/<int:rid>', view_func=update, methods=['PUT'])
    app.add_url_rule(f'/api/{kind}/<int:rid>', view_func=delete, methods=['DELETE'])


for _k in KINDS:
    make_crud(_k)


# ── 8. ANALYTICS (all numbers computed live from the database) ────────────────
def compute_analytics(uid, year):
    inc = Income.query.filter_by(user_id=uid, year=year).all()
    exp = Expenditure.query.filter_by(user_id=uid, year=year).all()
    inv = Investment.query.filter_by(user_id=uid, year=year).all()
    t_inc, t_exp = r2(sum(x.amount for x in inc)), r2(sum(x.amount for x in exp))
    t_inv, t_cur = r2(sum(x.invested_amt for x in inv)), r2(sum(x.current_value for x in inv))
    profit = r2(t_cur - t_inv)
    savings = r2(t_inc - t_exp - t_inv)
    monthly = {m: {'income': 0, 'expense': 0, 'investment': 0, 'savings': 0} for m in MONTHS}
    for x in inc: monthly[x.month]['income'] = r2(monthly[x.month]['income'] + x.amount)
    for x in exp: monthly[x.month]['expense'] = r2(monthly[x.month]['expense'] + x.amount)
    for x in inv: monthly[x.month]['investment'] = r2(monthly[x.month]['investment'] + x.invested_amt)
    for m in MONTHS:
        v = monthly[m]; v['savings'] = r2(v['income'] - v['expense'] - v['investment'])
    cats = {}
    for x in exp: cats[x.category] = r2(cats.get(x.category, 0) + x.amount)
    active = [m for m in MONTHS if any(monthly[m][k] for k in ('income', 'expense', 'investment'))]
    return {
        'year': year, 'total_income': t_inc, 'total_expense': t_exp, 'total_invested': t_inv,
        'total_current_value': t_cur, 'investment_profit': profit, 'savings': savings,
        'savings_rate': r2(savings / t_inc * 100) if t_inc else 0,
        'expense_ratio': r2(t_exp / t_inc * 100) if t_inc else 0,
        'investment_rate': r2(t_inv / t_inc * 100) if t_inc else 0,
        'investment_growth_rate': r2(profit / t_inv * 100) if t_inv else 0,
        'net_worth': r2(savings + t_cur), 'monthly_breakdown': monthly,
        'by_category': dict(sorted(cats.items(), key=lambda kv: -kv[1])),
        'active_months': active, 'has_data': bool(inc or exp or inv),
        'counts': {'income': len(inc), 'expenditure': len(exp), 'investments': len(inv)},
    }


@app.get('/api/analytics')
@login_required
def analytics():
    uid = current_user().id
    data = compute_analytics(uid, pick_year(uid))
    data['insights'] = ai_bot.quick_insights(data)
    return jsonify(data)


# ── 9. IMPORT / EXPORT / MANAGE DATA ──────────────────────────────────────────
ALIASES = {
    'date': ['date', 'transaction date', 'txn date', 'invest date', 'invest_date', 'day', 'on', 'when'],
    'amount': ['amount', 'amt', 'value', 'total', 'price', 'debit', 'credit', 'sum', 'cost', 'inr'],
    'category': ['category', 'cat', 'expense', 'expense type', 'head', 'spent on', 'description', 'item', 'purpose'],
    'source': ['source', 'income source', 'from', 'earned from', 'description', 'type of income'],
    'name': ['name', 'investment', 'investment name', 'holding', 'fund', 'scheme', 'asset', 'stock', 'description'],
    'type': ['type', 'kind', 'asset type', 'investment type', 'class', 'record type', 'entry', 'transaction type'],
    'invested_amt': ['invested_amt', 'invested', 'invested amount', 'buy amount', 'cost', 'principal', 'amount invested', 'amount'],
    'current_value': ['current_value', 'current value', 'current', 'market value', 'present value', 'value now', 'current amt'],
}


def map_headers(headers):
    norm = {h: re.sub(r'\s+', ' ', h.strip().lower().replace('_', ' ')) for h in headers}
    out = {}
    for field, names in ALIASES.items():
        names = [n.replace('_', ' ') for n in names]
        for h, n in norm.items():
            if n in names and h not in out.values():
                out[field] = h
                break
    return out


def detect_kind(row, mapping):
    t = str(row.get(mapping.get('type', ''), '') or '').strip().lower()
    if t in ('income', 'credit', 'earning', 'salary', 'in', 'cr'): return 'income'
    if t in ('expense', 'expenditure', 'debit', 'spending', 'out', 'dr'): return 'expenditure'
    if t in ('investment', 'invest', 'investments'): return 'investments'
    if 'invested_amt' in mapping and 'current_value' in mapping: return 'investments'
    return None


@app.post('/api/import')
@login_required
def import_data():
    """CSV upload.  Form fields: file, kind = auto | income | expenditure | investments"""
    f = request.files.get('file')
    if not f: return jsonify({'error': 'Choose a CSV file first.'}), 400
    raw = f.read()
    try: text = raw.decode('utf-8-sig')
    except UnicodeDecodeError: text = raw.decode('latin-1')
    try: dialect = csv.Sniffer().sniff(text[:2048], delimiters=',;\t|')
    except csv.Error: dialect = csv.excel
    rows = list(csv.DictReader(io.StringIO(text), dialect=dialect))
    if not rows: return jsonify({'error': 'The file has no data rows.'}), 400
    headers = [h for h in rows[0].keys() if h]
    mapping = map_headers(headers)
    forced = request.form.get('kind', 'auto')
    uid, added, skipped, errors = current_user().id, {'income': 0, 'expenditure': 0, 'investments': 0}, 0, []
    for n, row in enumerate(rows, start=2):
        kind = forced if forced in KINDS else detect_kind(row, mapping)
        if not kind:
            skipped += 1; errors.append(f'Row {n}: could not tell if it is income, expense or investment'); continue
        g = lambda f_: row.get(mapping.get(f_, ''), None)
        if kind == 'income':
            payload = {'date': g('date'), 'amount': g('amount'), 'source': g('source') or g('category') or 'Income'}
        elif kind == 'expenditure':
            payload = {'date': g('date'), 'amount': g('amount'), 'category': g('category') or g('source') or g('name')}
        else:
            t = str(g('type') or '').strip()
            name = g('name') or g('category') or g('source')
            invested = g('invested_amt') if g('invested_amt') not in (None, '') else g('amount')
            payload = {'date': g('date'), 'name': name,
                       'type': '' if t.lower() in ('investment', 'invest', 'investments') else t,
                       'invested_amt': invested, 'current_value': g('current_value')}
            if not payload['type']:
                payload['type'] = ai_bot.guess_investment_type(name)
        fields, err = build_fields(kind, payload)
        if err:
            skipped += 1
            if len(errors) < 8: errors.append(f'Row {n}: {err}')
            continue
        db.session.add(KINDS[kind](user_id=uid, **fields))
        added[kind] += 1
    db.session.commit()
    total = sum(added.values())
    if not total:
        return jsonify({'error': 'No rows could be imported. ' + ' | '.join(errors[:3]) +
                        ' Tip: include columns like date, amount, category.', 'errors': errors}), 400
    return jsonify({'message': f'Imported {total} record(s).', 'added': added, 'skipped': skipped,
                    'errors': errors, 'columns_detected': mapping})


@app.get('/api/export')
@login_required
def export_data():
    kind = request.args.get('type', 'all')
    uid = current_user().id
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(['type', 'date', 'name_or_category_or_source', 'investment_type', 'amount_or_invested', 'current_value'])
    if kind in ('all', 'income'):
        for r in Income.query.filter_by(user_id=uid).order_by(Income.date): w.writerow(['income', r.date, r.source, '', r.amount, ''])
    if kind in ('all', 'expenditure'):
        for r in Expenditure.query.filter_by(user_id=uid).order_by(Expenditure.date): w.writerow(['expense', r.date, r.category, '', r.amount, ''])
    if kind in ('all', 'investments'):
        for r in Investment.query.filter_by(user_id=uid).order_by(Investment.invest_date): w.writerow(['investment', r.invest_date, r.name, r.type, r.invested_amt, r.current_value])
    return Response(out.getvalue(), mimetype='text/csv',
                    headers={'Content-Disposition': f'attachment; filename=fintrack-{kind}.csv'})


@app.post('/api/data/clear')
@login_required
def clear_data():
    uid = current_user().id
    for M in KINDS.values(): M.query.filter_by(user_id=uid).delete()
    db.session.commit()
    return jsonify({'message': 'All your records were deleted.'})


@app.post('/api/data/sample')
@login_required
def load_sample():
    year = body().get('year') or 2024
    try: year = int(year)
    except (TypeError, ValueError): year = 2024
    if Income.query.filter_by(user_id=current_user().id, year=year).first():
        return jsonify({'error': f'You already have income data for {year}. Pick another year or clear first.'}), 409
    generate_sample_data(current_user().id, year)
    return jsonify({'message': f'Sample data for {year} added.', 'year': year})


# ── 10. AI ASSISTANT ──────────────────────────────────────────────────────────
@app.post('/api/chat')
@login_required
def chat():
    d = body()
    message = clean_text(d.get('message'), limit=1500)
    if not message: return jsonify({'error': 'Type a question first.'}), 400
    user = current_user()
    year = d.get('year') if isinstance(d.get('year'), int) else pick_year(user.id)

    # 1) natural-language actions: "add expense 500 groceries yesterday"
    action = ai_bot.parse_action(message)
    if action:
        kind, payload = action
        fields, err = build_fields(kind, payload)
        if err:
            return jsonify({'reply': f"I understood that as a new {kind} entry but: {err}", 'source': 'action'})
        item = KINDS[kind](user_id=user.id, **fields)
        db.session.add(item); db.session.commit()
        return jsonify({'reply': ai_bot.describe_action(kind, fields), 'source': 'action', 'refresh': True})

    # 2) answers: LLM when configured, otherwise the built-in local bot
    data = compute_analytics(user.id, year)
    data['holdings'] = [r.to_dict() for r in Investment.query.filter_by(user_id=user.id, year=year).all()]
    result = ai_bot.answer(message, data, user.full_name, d.get('history') or [])
    return jsonify(result)


@app.get('/api/chat/status')
@login_required
def chat_status():
    return jsonify({'provider': ai_bot.provider_name()})


# ── 11. FRONTEND + ENTRY POINT ────────────────────────────────────────────────
@app.get('/')
def home():
    return send_from_directory(STATIC_DIR, 'index.html')


@app.errorhandler(404)
def not_found(_):
    # Only /static/* and / are public. Source code and the database are never served.
    if request.path.startswith('/api/'):
        return jsonify({'error': 'Not found'}), 404
    return 'Not found', 404


init_db()   # also runs under gunicorn

if __name__ == '__main__':
    port = int(os.environ.get('PORT', 5000))
    print(f'\n FinTrack running ->  http://127.0.0.1:{port}')
    print(f' AI assistant mode: {ai_bot.provider_name()}\n')
    app.run(host='0.0.0.0', port=port, debug=False)
