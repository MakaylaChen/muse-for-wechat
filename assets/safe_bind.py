#!/usr/bin/env python3
"""Run inside an authorized Muse host, before registering the polling hook."""
import json
import os
from pathlib import Path
import secrets
import time

os.umask(0o077)
if not os.environ.get('ILINK_DATA_DIR'):
    raise SystemExit('请先指定本机私有 ILINK_DATA_DIR；不要放入同步或共享目录。')
import ilink


def main():
    if ilink.load_owner_ids():
        print('已有主人绑定，不会覆盖。')
        return 0
    token = ilink.load_session().get('bot_token')
    if not token:
        raise SystemExit('尚未授权，请先在 Muse 内完成扫码登录。')
    code = '绑定-' + secrets.token_hex(4).upper()
    print('请当面向用户展示下列验证码，请用户在 10 分钟内原样发给机器人；不要写入长期日志：', flush=True)
    print(code, flush=True)
    deadline = time.monotonic() + 600
    while time.monotonic() < deadline:
        session = ilink.load_session()
        try:
            result = ilink.api('POST', 'ilink/bot/getupdates',
                               {'get_updates_buf': session.get('cursor', ''),
                                'base_info': {'channel_version': ilink.CHANNEL_VERSION}}, token=token)
        except Exception:
            print('网络暂时不可用，稍后重试。', flush=True)
            time.sleep(5)
            continue
        if result.get('errcode', result.get('code', 0)) or result.get('ret', 0):
            raise SystemExit('微信拒绝请求或会话暂不可用；请检查官方授权流程，不会跳过验证。')
        for m in result.get('msgs') or []:
            text = ''.join((i.get('text_item') or {}).get('text', '') for i in m.get('item_list', []) if i.get('type') == 1)
            if (m.get('message_type') == 1 and m.get('from_user_id') and m.get('context_token')
                    and secrets.compare_digest(text.strip().encode(), code.encode())):
                ilink.save_owner(str(m['from_user_id']))
                ilink.save_contacts({str(m['from_user_id']): {'context_token': m['context_token'], 'updated_at': int(time.time())}})
                print('主人验证通过。现在可以注册 Hook。', flush=True)
                return 0
        if result.get('get_updates_buf'):
            session['cursor'] = result['get_updates_buf']
            ilink.save_session(session)
    print('主人绑定超时；运行本脚本生成新的验证码。')
    return 3


if __name__ == '__main__':
    raise SystemExit(main())
