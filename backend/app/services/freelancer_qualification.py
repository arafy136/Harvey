"""Conservative source-identity screening; uncertain mentions remain unverified."""
import re
from urllib.parse import urlsplit

_DOMAIN = re.compile(r"(?<![@\w-])(?:https?://)?(?:www\.)?[a-z0-9][a-z0-9-]*(?:\.[a-z0-9][a-z0-9-]*)*\.(?:com|org|net|ai|io|co|us|uk|ca|au|dev|app|biz)(?:/[^\s<>]*)?", re.I)
_REFERENCE = re.compile(r"\b(reference|references|example|examples|inspiration|competitor|competitors|similar to|similar websites?|like this|look like|replicate|clone|inspired by|such as|e\.g\.)\b", re.I)
_OWN_BEFORE = re.compile(r"\b(?:my|our|the client's|company's|business's|existing|entire)\s+(?:(?:company|business|current|existing|live)\s+)?(?:website|site|domain|platform)\b[^\n]{0,60}$|\b(?:maintain|manage|improve|audit|optimi[sz]e)\s+(?:the\s+)?(?:entire\s+)?$", re.I)
_OWN_AFTER = re.compile(r"^\s*(?:website|site|platform|is (?:my|our) (?:website|site|company|business))\b", re.I)
_NAME = re.compile(r"\b(?:my|our)\s+(?:company|business|brand)\s+(?:is\s+called|is|named|name\s+is|:)\s*([A-Z][A-Za-z0-9&' -]{1,55})", re.I)
_BLOCKED = ('freelancer.com','upwork.com','linkedin.com','facebook.com','instagram.com','youtube.com','youtu.be','google.com','example.com','example.org')

def qualify_freelancer(title, description):
    text = (str(title or '') + '\n' + str(description or ''))[:12000]
    references = []
    for match in _DOMAIN.finditer(text):
        raw = match.group().rstrip('.,);]')
        url = raw if raw.lower().startswith(('http://','https://')) else 'https://' + raw
        host = (urlsplit(url).hostname or '').lower().removeprefix('www.')
        if any(host == d or host.endswith('.'+d) for d in _BLOCKED):
            continue
        line_start = text.rfind('\n', 0, match.start()) + 1
        line_end = text.find('\n', match.end())
        if line_end < 0: line_end = len(text)
        before = text[max(line_start, match.start()-100):match.start()]
        after = text[match.end():min(line_end, match.end()+70)]
        # Reference wording close to this URL overrides a generic ownership phrase.
        if _REFERENCE.search(before[-85:] + ' ' + after[:45]):
            references.append(raw)
            continue
        if _OWN_BEFORE.search(before) or _OWN_AFTER.search(after):
            return {'status':'qualified', 'company_name':None, 'company_website':url,
                    'reason':'Listing explicitly associates this website with the client; identity still requires verification.'}
    for line in text.splitlines():
        if _REFERENCE.search(line): continue
        match = _NAME.search(line)
        if match:
            name = re.split(r'[.,;:!\n]', match.group(1))[0].strip(' -')
            if len(name) >= 2 and not re.match(r'^(?:a|an|the|new|small|local|looking|based)\b', name, re.I):
                return {'status':'qualified', 'company_name':name, 'company_website':None,
                        'reason':'Listing explicitly states a business name; identity still requires verification.'}
    if references:
        return {'status':'reference_only', 'company_name':None, 'company_website':None,
                'reason':'Website mentions appear to be examples, competitors or references, not the client.'}
    return {'status':'needs_review', 'company_name':None, 'company_website':None,
            'reason':'No clearly attributed client business name or website found.'}
