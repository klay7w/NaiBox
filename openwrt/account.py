"""Export a local self-service snapshot for the NaiBox LuCI account tab."""
import hashlib
import json
import os
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'desktop' / 'src'))
from common import campus


def amount(value):
    value = str(value).strip().replace(',', '').strip('¥￥元 ')
    if re.fullmatch(r'-?\d{1,12}(?:\.\d+)?', value):
        return float(value)


def snapshot(data):
    devices = [{'id': hashlib.sha256(mac.encode()).hexdigest()[:16], 'suffix': mac[-4:],
                'kind': d['kind'], 'time': d['time'], 'online': bool(d.get('在线')), 'bound': bool(d.get('绑定'))}
               for mac, d in data['devices'].items()]
    bills = []
    for month, plan, mb, rent, cost in sorted(data['bills'], reverse=True):
        if not re.fullmatch(r'\d{4}-\d\d', month):
            continue
        size, base, extra = map(amount, (mb, rent, cost))
        bills.append({'month': month, 'plan': plan, 'gb': size/1024 if size is not None and size >= 0 else None,
                      'fee': round(base + extra, 2) if base is not None and extra is not None else None})

    def units(text):
        return re.sub(r'(?<=\d)\s*([KMGT]B|元)$', r' \1', text)

    return {'format': 'naibox-1', 'ts': int(time.time()), 'balance': units(data['balance']),
            'used': units(data['used']), 'method': data['method'], 'bills': bills,
            'devices': devices, 'confirmed': len(data['confirmed']) == 2}


if __name__ == '__main__':
    try:
        with campus.sync_playwright() as pw, campus.open_profile(pw) as context:
            page = context.pages[0] if context.pages else context.new_page()
            data = campus.Query().query_page(page)
    except (campus.Error, ValueError):
        sys.exit('查询失败，请关闭其他 NaiBox 查询窗口并检查本机浏览器与学校自助服务。')
    if not data:
        sys.exit('已取消查询')
    path = Path('NaiBox-account-' + str(int(time.time())) + '.json')
    with path.open('x', encoding='utf-8', opener=lambda name, flags: os.open(name, flags, 0o600)) as output:
        json.dump(snapshot(data), output, ensure_ascii=False)
    print('请在 LuCI 的账户页导入，使用后删除文件。', path.resolve())
