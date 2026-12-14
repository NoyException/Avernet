"""Model adapter and finite transport/protocol retry; no semantic repair."""
import json
import os
import time
import urllib.request
from dataclasses import asdict
from .errors import CapacityError, ModelRetryError

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise ValueError('Model endpoint redirects are not supported')


class Model:
    def __init__(self, base_url, api_key, model):
        self.url = base_url.rstrip('/')
        if not self.url.endswith('/chat/completions'):
            self.url += '/chat/completions'
        self.api_key, self.model = api_key, model

    @classmethod
    def from_env(cls):
        names = ('OPENCLAW_OPENAI_BASE_URL', 'OPENCLAW_OPENAI_API_KEY', 'OPENCLAW_OPENAI_MODEL_ID')
        values = [os.environ.get(k, '').strip() for k in names]
        if not all(values):
            raise ValueError('Configure ' + ', '.join(names))
        return cls(*values)

    def complete(self, messages):
        body = json.dumps(dict(model=self.model, temperature=0, messages=[asdict(m) for m in messages],
                               max_tokens=8192, enable_thinking=False), ensure_ascii=False).encode()
        if len(body) > 131072:
            raise CapacityError('Model request exceeds 128 KiB')
        request = urllib.request.Request(self.url, data=body, method='POST', headers={
            'Authorization': 'Bearer ' + self.api_key, 'Content-Type': 'application/json'})
        with urllib.request.build_opener(NoRedirect()).open(request, timeout=240) as response:
            raw = response.read(2_097_153)
        if len(raw) > 2_097_152:
            raise ValueError('Model response exceeds limit')
        result = json.loads(raw)
        choice = result['choices'][0]
        if choice.get('finish_reason') == 'length':
            raise ValueError('Truncated model response')
        content = choice['message']['content']
        if not isinstance(content, str):
            raise ValueError('Missing textual model response')
        return content


def retry(model, messages, decode, sleep=time.sleep):
    for attempt in range(3):
        phase = 'model_transport'
        try:
            content = model.complete(messages)
            phase = 'model_protocol'
            return decode(content)
        except CapacityError:
            raise
        except Exception as error:
            if attempt == 2:
                # Preserve only safe classification, never exception text, URL or provider body.
                status = getattr(error, 'code', 0)
                raise ModelRetryError(phase, type(error).__name__, status if type(status) is int else 0) from None
            sleep(0.3 * (attempt + 1))
