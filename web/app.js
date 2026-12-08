const fragment = new URLSearchParams(location.hash.slice(1));
if (fragment.has('token')) { sessionStorage.setItem('mfw-token', fragment.get('token')); history.replaceState(null, '', '/'); }
const token = sessionStorage.getItem('mfw-token') || '';
const $ = (id) => document.getElementById(id);
const phaseNames = {idle:'未连接',qr:'等待扫码',binding:'等待主人验证',ready:'已授权',running:'微信测试运行中',reconnecting:'正在重连',stopping:'正在停止',stopped:'已停止',needs_auth:'需要重新授权',error:'需要处理'};
let state;
async function request(path, options={}) {
  const result = await fetch(path, {...options, headers:{'X-MFW-Token':token, ...(options.headers || {})}});
  if (!result.ok) { const body = await result.json(); throw new Error(body.error || '暂时无法连接本机程序。'); }
  return result;
}
async function action(name, value='') {
  try { await request('/api/action', {method:'POST', headers:{'Content-Type':'application/json'},body:JSON.stringify({action:name,value})}); }
  catch (e) { $('notice').textContent=e.message; }
}
document.querySelectorAll('[data-action]').forEach(button => button.addEventListener('click', () => action(button.dataset.action)));
$('demo-bind').onclick = () => action('demo-bind',$('demo-bind-input').value);
$('demo-message').onclick = () => action('demo-message',$('demo-message-input').value);
$('reauthorize').onclick = () => {if(confirm('清除本机微信授权、主人绑定和测试队列，然后重新扫码？')) action('reauthorize');};
$('quit').onclick = async () => { if(confirm('退出后机器人连接会停止。确定退出？')) {await action('quit'); $('notice').textContent='程序已退出，可以关闭此窗口。'; clearInterval(timer);} };
$('bundle').onclick = async () => {
  try { const response = await request('/api/muse-bundle'); const url = URL.createObjectURL(await response.blob()); const a = document.createElement('a'); a.href=url; a.download='Muse-Hook-Setup.zip'; a.click(); setTimeout(()=>URL.revokeObjectURL(url),5000); }
  catch(e) { $('notice').textContent=e.message; }
};
function render(s) {
  state=s;
  $('open-demo').hidden=s.demo;
  document.body.classList.toggle('demo', s.demo);
  $('demo-banner').hidden=!s.demo;
  $('mode').textContent=s.demo?'模拟演示 · 离线':'本机连接器 · MVP';
  $('muse-status').textContent=s.muse.compatible?'已检测到 Hook 环境':s.muse.appInstalled?'已安装 Muse · 接口环境未就绪':'未检测到 Muse 接入环境';
  $('muse-dot').classList.toggle('ok',s.muse.compatible);
  $('muse-message').textContent=s.muse.message;
  $('phase').textContent=phaseNames[s.phase] || s.phase;
  $('notice').textContent=s.notice || '准备好后，点击开始连接。';
  $('qr-area').hidden=s.phase!=='qr';
  if(s.qr) $('qr-image').src=s.qr; else $('qr-image').removeAttribute('src');
  $('qr-image').hidden=!s.qr;
  $('binding-area').hidden=s.phase!=='binding';
  $('binding-code').textContent=s.bindingCode;
  $('connect').hidden=!['idle','stopped','error','needs_auth'].includes(s.phase);
  $('start').hidden=!['ready','stopped'].includes(s.phase);
  $('rebind').hidden=!(s.phase==='error' && !s.bindingCode);
  $('stop').hidden=['idle','stopped','stopping'].includes(s.phase);
  $('reauthorize').hidden=!['stopped','error','needs_auth','ready'].includes(s.phase);
  $('test').disabled=s.phase!=='running';
  $('received').textContent=s.received;
  $('sent').textContent=s.sent;
  $('confirmed').textContent=s.phoneConfirmed?(s.demo?'模拟通过':'已通过'):'待核验';
  const delivery = {submitted:'服务端已受理，等待你从手机回发测试码。',simulated:'模拟发送完成，未访问微信。',unconfirmed:'结果未确认，请在手机上核实；不会自动重发。',sending:'正在提交测试消息…'};
  $('delivery').textContent=delivery[s.delivery] || '服务端受理不等于手机收到；以手机回发测试码为准。';
  $('connection-title').textContent=phaseNames[s.phase] || '等待连接';
  $('connection-detail').textContent=s.phase==='reconnecting'?`已尝试 ${s.retries} 次，恢复后自动继续。`:s.phase==='running'?'文字回声测试已启动。Muse 助理接入仍需单独验证。':'跟着左侧步骤，完成第一次连接。';
  $('wechat-channel').textContent=s.phase==='running'?(s.demo?'模拟连接':'测试中'):phaseNames[s.phase];
  $('events').replaceChildren(...s.events.map(e=>{const li=document.createElement('li'); const time=document.createElement('time');time.textContent=e.time;const p=document.createElement('p');p.textContent=e.text;li.append(time,p);return li;}));
}
let polling=false;
async function refresh() {
  if(polling)return; polling=true;
  try {render(await (await request('/api/state')).json());}
  catch(e){$('notice').textContent=e.message;}
  finally{polling=false;}
}
refresh(); const timer=setInterval(refresh,1000);
