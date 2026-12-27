"""Standard API rates, checked 2026-12-25. Integer rates in milli-USD per 1M tokens.
https://developers.openai.com/api/docs/pricing/
https://platform.claude.com/docs/en/about-claude/pricing
https://www.anthropic.com/news/3-5-models-and-computer-use
"""

# Vietcombank USD sell rate, 25 Dec 2026
# https://portal.vietcombank.com.vn/Usercontrols/TVPortal.TyGia/pXML.aspx?b=1
USD_VND = 26080
RATE_DATE = '25/12/2026'
# Fresh input, cached input, output, short write, extended write
RATES = {
    'gpt-4o': (2500, 1250, 10000, 2500, 2500),
    'gpt-4o-mini': (150, 75, 600, 150, 150),
    'gpt-6-luna': (100, 10, 500, 125, 250),
    'claude-haiku-5-5': (100, 10, 500, 125, 200),
    'claude-haiku-4-5': (1000, 100, 5000, 1250, 2000),
    'claude-sonnet-4-5': (3000, 300, 15000, 3750, 6000),
    'claude-sonnet-4-6': (3000, 300, 15000, 3750, 6000),
    'claude-3-5-haiku-20241022': (800, 80, 4000, 1000, 1600),
}
RATES['claude-haiku-4-5-20251001'] = RATES['claude-haiku-4-5']
RATES['claude-sonnet-4-5-20250929'] = RATES['claude-sonnet-4-5']


def add_price(totals, model, prompt, output, reads=0, writes=0, extended=0):
    """Price each request independently. Prompt includes all cache activity."""
    rates = RATES.get(model)
    counts = (prompt - reads - writes, reads, output, writes - extended, extended)
    if not rates or min(counts) < 0 or not sum(counts):
        totals['price_unavailable'] = True
        return
    if model == 'gpt-6-luna' and prompt > 272000:
        rates = (200, 20, 750, 250, 500)
    elif model == 'claude-haiku-5-5' and prompt > 100000:
        rates = (500, 50, 2500, 625, 1000)
    nanos = sum(n * price for n, price in zip(counts, rates))
    totals['_list_nanos'] = totals.get('_list_nanos', 0) + nanos


def finish_price(totals):
    nanos = totals.pop('_list_nanos', None)
    if nanos is not None and not totals.get('price_unavailable'):
        totals.update(cost_vnd=nanos * USD_VND / 1_000_000_000,
                      usd_vnd=USD_VND, rate_date=RATE_DATE)
