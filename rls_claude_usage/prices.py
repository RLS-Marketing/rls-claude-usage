"""
Anthropic list prices, USD per million tokens: (input, output, cache read).
Checked against the Claude pricing page, 2026-10.

Cache writes are priced off input: 1.25x for the 5-minute TTL, 2x for the
1-hour TTL (which Claude Code uses). Web searches cost $10 per 1,000.

Only used when a session has no cost record from Claude Code itself (see
transcripts.py). A model that is not listed here is reported as unpriced,
never counted as zero: add it from the pricing page.
"""
import re

PRICES = {
    'claude-fable-5-2': (8, 40, 0.2),
    'claude-mythos-5-2': (8, 40, 0.2),
    'claude-fable-5-1': (10, 50, 0.25),
    'claude-mythos-5-1': (10, 50, 0.25),
    'claude-fable-5': (10, 50, 1),
    'claude-mythos-5': (10, 50, 1),
    'claude-opus-5-5': (4, 20, 0.2),
    'claude-opus-5': (5, 25, 0.5),
    'claude-opus-4-8': (5, 25, 0.5),
    'claude-opus-4-7': (5, 25, 0.5),
    'claude-opus-4-6': (5, 25, 0.5),
    'claude-sonnet-5-5': (2, 10, 0.2),
    'claude-sonnet-5': (2, 10, 0.2),
    'claude-sonnet-4-6': (3, 15, 0.3),
    # Haiku 5.5 doubles past 100K-token prompts; not modelled (Claude Code's own figure is).
    'claude-haiku-5-5': (0.1, 0.5, 0.01),
    'claude-haiku-4-5': (1, 5, 0.1),
}

WEB_SEARCH_USD = 0.01


def _n(v):
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) else 0


def _d(v):
    return v if isinstance(v, dict) else {}


def price_of(model):
    """The price row for a model id; a dated snapshot (claude-haiku-4-5-20251001) uses its base row."""
    if not isinstance(model, str) or not model:
        return None
    if model in PRICES:
        return PRICES[model]
    m = re.match(r'^(.*)-\d{8}$', model)
    return PRICES.get(m.group(1)) if m else None


def usage_cost(model, u):
    """USD for one API call's `usage` block, or None when the model is not priced."""
    p = price_of(model)
    if not p:
        return None
    inp, out, read = p
    cc = _d(u.get('cache_creation'))
    cw1h = _n(cc.get('ephemeral_1h_input_tokens'))
    cw5m = cc.get('ephemeral_5m_input_tokens')
    cw5m = _n(cw5m) if cw5m is not None else max(_n(u.get('cache_creation_input_tokens')) - cw1h, 0)
    return ((_n(u.get('input_tokens')) * inp + _n(u.get('output_tokens')) * out
             + _n(u.get('cache_read_input_tokens')) * read + cw1h * inp * 2 + cw5m * inp * 1.25) / 1e6
            + _n(_d(u.get('server_tool_use')).get('web_search_requests')) * WEB_SEARCH_USD)


def usage_tokens(u):
    """All billed tokens in a `usage` block (cache reads are most of them, but few of the dollars)."""
    return (_n(u.get('input_tokens')) + _n(u.get('output_tokens')) + _n(u.get('cache_read_input_tokens'))
            + _n(u.get('cache_creation_input_tokens')))
