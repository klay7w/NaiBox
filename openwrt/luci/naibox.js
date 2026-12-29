'use strict';
'require view';
'require rpc';
'require poll';

const statusRPC = rpc.declare({object:'naibox', method:'status', params:['guide'], reject:true});
const historyRPC = rpc.declare({object:'naibox', method:'history', params:['after'], reject:true});
const change = rpc.declare({object:'naibox', method:'change', params:['key','value'], reject:true});
const save = rpc.declare({object:'naibox', method:'save', params:['user','password'], reject:true});
const paths = {
  "设备": "M3 4h18v12H3z M8 20h8 M12 16v4",
  "手机": "M7 2h10q1 0 1 2v16q0 2-1 2H7q-1 0-1-2V4q0-2 1-2 M11 19h2",
  "网络": "M2 8Q12 0 22 8 M5.5 12Q12 6.7 18.5 12 M9 16Q12 13.6 15 16 M12 19h.01",
  "统计": "M4 20V11h3v9z M10.5 20V4h3v16z M17 20V8h3v12z",
  "账户": "M12 3a4 4 0 1 1 0 8a4 4 0 1 1 0-8 M4 21v-2q0-5 8-5t8 5v2z",
  "设置": "M4 6h6m4 0h6 M4 12h10m4 0h2 M4 18h3m4 0h9 M10 6a2 2 0 1 0 4 0a2 2 0 1 0 -4 0 M14 12a2 2 0 1 0 4 0a2 2 0 1 0 -4 0 M7 18a2 2 0 1 0 4 0a2 2 0 1 0 -4 0",
  "认证": "M12 2l8 3v6q0 7-8 11-8-4-8-11V5z M8.8 11.5l2.2 2.2 4.5-4.5",
  "重连": "M3 5v5h5 M21 19v-5h-5 M3 10a9 9 0 0 1 17-2 M21 14a9 9 0 0 1-17 2",
  "信号": "M4 19v-2 M9 19v-6 M14 19V9 M19 19V5"
};
const tabs = ['网络','账户','统计','设置'];
const portal = 'https://w.seu.edu.cn/', service = 'https://selfservice.seu.edu.cn/Self/';
const colors = ['#236be3','#8b60db','#dc8520','#098461','#236be3'];
const modes = ['每日无线断开','外网异常时长','自动恢复次数','平均恢复耗时','高延迟时长','网关延迟热力图'];
const esc = v => String(v ?? '—').replace(/[&<>"']/g, c => '&#'+c.charCodeAt(0)+';');
const icon = (key, cls='') => `<svg class="${cls}" viewBox="0 0 24 24" aria-hidden="true"><path d="${paths[key]}" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"/></svg>`;
const button = (action, text, cls='link') => `<button type="button" class="${cls}" data-go="${esc(action)}">${text}</button>`;
const link = (url, text) => `<a href="${url}" target="_blank" rel="noopener noreferrer">${text} ↗</a>`;
const toggle = (key, text, checked) => `<button class="switch" type="button" data-go="${key}" role="switch" aria-label="${text}" aria-checked="${!!checked}"></button>`;
const picker = (key, title, items, selected) => `<select data-pick="${key}" aria-label="${title}">${items.map((s,i)=>`<option value="${i}" ${i===selected?'selected':''}>${esc(s)}</option>`).join('')}</select>`;
const fields = pairs => `<div class="split">${pairs.map(([key,value])=>`<div><small>${esc(key)}</small><strong class="big">${esc(value)}</strong></div>`).join('')}</div>`;
const time = t => new Date(t*1000).toTimeString().slice(0,8);
const stamp = t => new Date(t*1000).toLocaleDateString('zh-CN',{month:'2-digit',day:'2-digit'})+' '+time(t);
const duration = t => t>=3600 ? Math.floor(t/3600)+' 小时 '+Math.floor(t%3600/60)+' 分' : t>=60 ? Math.floor(t/60)+' 分 '+Math.floor(t%60)+' 秒' : Math.round(t)+' 秒';
const num = v => v == null ? '—' : String(+v.toFixed(1));
const dayStart = t => new Date(t*1000).setHours(0,0,0,0)/1000;
const mean = a => a.length ? a.reduce((x,y)=>x+y,0)/a.length : null;
function median(a) {
    if (!a.length) return null;
    const b = a.slice().sort((x,y)=>x-y);
    return (b[Math.floor((b.length-1)/2)]+b[Math.floor(b.length/2)])/2;
}
function metrics(packets) {
    const a = packets.filter(n=>n!=null);
    return [median(a),mean(a.slice(1).map((n,i)=>Math.abs(n-a[i]))),packets.length ? 100*(1-a.length/packets.length) : null];
}
function issue(r) {
    if (!r.connected) return r.dev ? '无线断开' : '未连接校园网';
    if (!r.ip || r.ip.startsWith('169.254.')) return '地址异常';
    if (!r.reachable) {
        if (r.account==='offline') return '账号离线';
        if (r.external==='curl-6' && r.backup==='curl-6') return '域名解析异常';
        if (r.account==='unknown' && r.campus!=='200' && r.probes?.every(n=>n==null)) return '网关与校内失联';
        return '联网探测异常';
    }
    if (r.account!=='online') return r.portal==='curl-28'?'认证查询超时':'认证待核实';
    if (r.backup==='200') return '主站异常';
    if (r.metrics[0]>=120 || r.metrics[1]>=60 || r.metrics[2]>0) return '网关波动';
    return '';
}
function analyze(rows) {
    let prior, failure, since, pending, issueName, outage;
    const events=[], packets=[], drops=[], switches=[], restored=[];
    for (const r of rows) {
        if (r.start || !prior || r.ts-prior.ts>45 || prior.network!==r.network) {
            prior=failure=pending=since=issueName=outage=null;
            packets.length=0;
        }
        while (packets.length && packets[0].ts<=r.ts-60) packets.shift();
        if (!r.connected || r.dev!==prior?.dev || r.ip!==prior?.ip || r.gateway!==prior?.gateway) packets.length=0;
        packets.push(r);
        r.metrics=metrics(packets.flatMap(x=>x.probes||[]));
        r.problem=issue(r);
        r.span=0;
        if (prior) prior.span=r.ts-prior.ts;
        if (prior?.connected && !r.connected) {
            failure={ts:r.ts,kind:'无线断开',manual:r.message==='Manually disconnected'};
            drops.push(failure);
            events.push(failure);
        }
        if (r.connected && !prior?.connected) {
            since=r.ts;
            events.push({ts:r.ts,kind:'无线已连接'});
            if (failure) { failure.duration=r.ts-failure.ts; failure=null; }
        }
        if (r.bssid && r.dev===prior?.dev && prior?.bssid && r.bssid!==prior.bssid) switches.push({ts:r.ts,from:prior.bssid,to:r.bssid});
        if (!r.reachable && r.dev && !outage) outage=r;
        if (r.reachable && outage) {
            restored.push({ts:r.ts,duration:r.ts-outage.ts});
            outage=null;
        }
        if (r.action) { pending=r.action; events.push({ts:r.ts,kind:r.action}); }
        if (pending && r.reachable && (pending==='开始自动重连'||r.account==='online')) {
            events.push({ts:r.ts,kind:pending==='开始自动重连'?'自动重连后在线':'自动认证后在线',auto:true});
            pending=null;
        }
        if (r.problem!==issueName && r.problem && r.problem!=='无线断开') events.push({ts:r.ts,kind:r.problem});
        issueName=r.problem;
        prior=r;
    }
    return {events:events.reverse(),drops,switches,since,restored};
}
// Match desktop/src/common/health.py patterns(). Ignore intentional disconnects.
function patterns(drops) {
    const times=drops.filter(e=>!e.manual), minutes=new Map(), gaps=new Map(), matches=[];
    function add(map,k,e) {
        if(!map.has(k)) map.set(k,[]);
        map.get(k).push(e);
    }
    times.forEach((e,i)=>{
        add(minutes,new Date(e.ts*1000).getMinutes(),e);
        const diff=e.ts-times[i-1]?.ts, gap=Math.round(diff/60);
        if(diff>=300 && diff<=86400 && Math.abs(diff-gap*60)<=10) add(gaps,gap,e);
    });
    for(const [m,group] of minutes) {
        const n=new Set(group.map(e=>dayStart(e.ts))).size;
        if(n>=3 && group.length>=times.length*.08) matches.push([`第 ${String(m).padStart(2,'0')} 分钟　${n} 天 · ${group.length} 次`,group]);
    }
    for(const [gap,group] of gaps) if(group.length>=3) matches.push([`间隔约 ${gap%60?gap+' 分钟':gap/60+' 小时'}　${group.length} 组 · ±10 秒`,group]);
    return matches;
}
function plot(values,color,large=false) {
    const points=values.filter(Number.isFinite);
    if (!points.length) return large ? '<p class="empty">暂无采样</p>' : '<svg></svg>';
    const max=Math.max(...points,1), width=large?360:115, height=large?100:28;
    let d='', start=true;
    values.forEach((v,i)=>{
        if (v==null) { start=true; return; }
        d+=(start?'M':'L')+(2+(width-4)*i/Math.max(1,values.length-1)).toFixed(1)+' '+(height-3-v/max*(height-7)).toFixed(1);
        if(start) d+='h.1';
        start=false;
    });
    return `<svg class="${large?'plot':''}" viewBox="0 0 ${width} ${height}" preserveAspectRatio="none"><path d="${d}" fill="none" stroke="${color}" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/></svg>`;
}
function bars(values, captions) {
    const high=Math.max(...values,1);
    return `<div class="bars">${values.map((n,i)=>`<i title="${esc(captions[i])} · ${num(n)}" class="${n===high?'peak':''}" style="height:${n?Math.max(3,n/high*100):1}%"></i>`).join('')}</div><div class="line"><small>${esc(captions[0])}</small><small>${esc(captions.at(-1))}</small></div>`;
}
function download(name, text) {
    const a=document.createElement('a');
    a.href=URL.createObjectURL(new Blob([text],{type:'text/plain;charset=utf-8'}));
    a.download=name; a.click(); setTimeout(()=>URL.revokeObjectURL(a.href),1000);
}

return view.extend({
    handleSaveApply:null, handleSave:null, handleReset:null,
    render: function() {
        const host=document.createElement('div'), root=host.attachShadow({mode:'open'});
        const $=s=>root.querySelector(s);
        const store=(k,v)=>v===undefined ? localStorage.getItem('naibox.'+k) : localStorage.setItem('naibox.'+k,v);
        let page=0, sub=0, openGuide=store('guide')!=='hide', metric=-1, selected=0;
        let s, latest, live, rows=[], rates=[], stats=analyze([]), account, busy=false, reading=false;
        const period={pattern:0,range:1,days:2,chart:0,ap:0,when:3,kind:0};
        let unit=store('unit')==='Mbps'?1:0, prev, issueList=[], filtered=[];
        const canWrite=L.hasViewPermission();
        const wrap=`<link rel="stylesheet" href="${L.resource('naibox.css')}"><div class="box"><nav>${tabs.map((t,i)=>button('nav:'+i,icon(t)+t,'')).join('')}</nav><div class="error" hidden></div><main><p class="empty">正在检测…</p></main><footer></footer></div><dialog><div class="line"><h3></h3>${button('close','×','plain')}</div><div class="body"></div></dialog>`;
        root.innerHTML=wrap;
        function error(message) { $('.error').textContent=message; $('.error').hidden=!message; }
        function modal(title,html) {
            $('dialog h3').textContent=title; $('.body').innerHTML=html;
            if (!$('dialog').open) $('dialog').showModal();
        }
        function go(p,i=0) { page=p; sub=i; selected=0; draw(); }
        function segment(names) { return `<div class="tabs">${names.map((t,i)=>button('sub:'+i,t,i===sub?'on':'')).join('')}</div>`; }
        function summary(start, long=false) {
            const dt=rows.reduce((a,r)=>a+(r.ip && r.reachable===false?Math.max(0,r.ts+r.span-Math.max(start,r.ts)):0),0);
            return fields([['无线断开',stats.drops.filter(x=>x.ts>=start).length],['自动恢复',stats.events.filter(x=>x.ts>=start&&x.auto).length],[long?'外网异常时长':'外网异常',rows.at(-1)?.ts>=start?duration(dt):'—']]);
        }
        function guide(online) {
            const steps=[['连接校园网',s.link?.connected,link(L.url('admin/network/wireless'),'Wi-Fi 设置')],['完成校园网认证',online,link(portal,'手动认证')],['开启后台监测',s.running,button('enabled','开启监测')],['开启自动重连与认证',s.config.reconnect&&s.config.auth&&s.saved&&!s.paused,(!s.config.reconnect?button('reconnect','开启自动重连'):'')+(!s.config.auth||!s.saved?button('auth','设置自动认证'):button('manage','管理'))]];
            if (steps.every(step=>step[1]) && store('guide')!=='show') {
                openGuide=false; store('guide','hide'); return '';
            }
            return `<section><div class="row"><h3>快速上手</h3><small>${steps.filter(a=>a[1]).length} / 4</small>${button('dismiss','×','plain end')}</div>${steps.map(([t,ok,action],i)=>`<div class="row"><span class="circle ${ok?'done':''}">${ok?'✓':i+1}</span>${t}<span class="end">${ok?'':action}</span></div>`).join('<hr>')}</section>`;
        }
        function authNote() {
            if (!s.saved || !s.config.auth) return '';
            if (!s.running) return '监测已停';
            if (s.config.until>s.now) return time(s.config.until).slice(0,5)+' 恢复';
            return s.paused?'待确认':'';
        }
        function home() {
            const l=s.link, connected=!!l?.connected;
            const stale=s.running && latest && s.now-latest.ts>45;
            const state=stale?'采样超时':live?.reachable?'外网可用':live?.problem || (connected?'已连接':'未连接');
            const status=live?.account ?? (openGuide?s.guideAccount:null), online=status==='online';
            const ago=s.now-[900,3600,21600][period.range];
            const trend=rows.filter(r=>r.ts>=ago);
            const labels=['延迟','抖动','丢包','下载','上传'];
            const speed=i=>num(rates.at(-1)?.[i]);
            const band=live?.frequency>=5925?'6 GHz':live?.frequency>=4900?'5 GHz':live?.frequency?'2.4 GHz':'';
            return (openGuide?guide(online):'')+`<section>
            <div class="row">${icon('网络','wifi')}<div class="grow"><h2>SEU-WLAN</h2><small>${esc(state)}${connected&&live&&stats.since?'　·　'+duration(live.seconds!=null?live.seconds+s.now-live.ts:s.now-stats.since):''}</small></div>
            ${button(l?'connect':'wifi',l?(connected?'断开':'连接'):'Wi-Fi 设置 ↗','') }${button('more','•••','plain')}</div><hr>
            <div class="row">${icon('认证')}校园网认证 <b class="${online?'good':'warn'}">${online?'在线':status==='offline'?'离线':'—'}</b><span class="end">${link(portal,'手动认证')}</span></div>
            <div class="row">${icon('重连')}自动重连 ${toggle('reconnect','自动重连',s.config.reconnect)}<span class="end">自动认证</span><small>${authNote()}</small>${toggle('auth','自动认证',s.saved&&s.config.auth)}</div>
            ${s.paused&&s.saved?'<small class="warn">上次认证待确认，请手动登录或更新凭据。</small>':''}</section>
            <section><div class="line"><h3>网关质量</h3>${picker('range','网关趋势范围',['近 15 分钟','近 1 小时','近 6 小时'],period.range)}</div>
            <div class="split">${labels.slice(0,3).map((t,i)=>button('metric:'+i,`<small>${t}</small><strong class="big">${num(live?.metrics[i])} <small>${i===2?'%':'ms'}</small></strong>${plot(trend.map(r=>r.metrics[i]),colors[i])}`,'metric'+(metric===i?' on':''))).join('')}</div>
            ${metric<0?'':`<div class="hint">${labels[metric]} · ${metric<3?['近 15 分钟','近 1 小时','近 6 小时'][period.range]:'近 60 秒'}</div>${plot(metric<3?trend.map(r=>r.metrics[metric]):rates.map(a=>a[metric-3]),colors[metric],true)}`}<hr>
            <div class="row">${icon('信号')}<small>信号</small><b>${live?.signal==null?'—':live.signal+' %'}</b><progress value="${live?.signal||0}" max="100"></progress>${button('details',(band?band+' · ':'信道 ')+(live?.channel??'—')+' ›')}</div>
            <div class="split">${['↓ 下载','↑ 上传'].map((t,i)=>button('metric:'+(3+i),t+'　'+speed(i)+' '+(unit?'Mbps':'MB/s'),'speed'+(metric===i+3?' on':''))).join('')}</div></section>
            <section><div class="line"><h3>今日</h3>${button('nav:2','统计 ›')}</div>${summary(dayStart(s.now))}<hr><div class="line"><h3>最近活动</h3>${button('records','全部 ›')}</div>
            ${stats.events.slice(0,3).map((e,i)=>button('event:'+i,`<span class="dot ${e.kind==='无线已连接'||e.auto?'good':'warn'}"></span>${esc(e.kind)}<small>${time(e.ts)}</small>`,'item')).join('')||'<small>暂无活动</small>'}</section>`;
        }
        const line=(label,value)=>`<div class="line"><span>${esc(label)}</span><span>${esc(value)}</span></div>`;
        function accountView() {
            const header=segment(['概览','设备','账单']);
            const title=['校园网账户','我的设备','历史账单'][sub];
            const top=`<section><div class="line"><h3>${title}</h3><small>${account?stamp(account.ts):''}</small>${button('import',account?'重新导入':'导入查询结果','primary')}</div>`;
            const bottom=`<div class="line">${link(service,'自助服务')}${account?button('clear','清除本次数据'):''}</div></section>`;
            if (!account) return header+top+'<p>请在电脑上运行可选的 NaiBox 账户查询工具，在学校页面登录后导入生成的 JSON 文件。</p><small>数据仅在当前页面读取，刷新后清除。统一认证登录信息留在电脑上。</small>'+bottom;
            const {devices,bills,confirmed}=account;
            const total=k=>bills.length && bills.every(b=>Number.isFinite(b[k])) ? bills.reduce((n,b)=>n+b[k],0) : null;
            const money=n=>n==null?'—':n.toFixed(2)+' 元';
            const traffic=n=>n==null?'—':n.toFixed(2)+' GB';
            if (sub===1) return header+top+`<small>${confirmed?'已查询在线和绑定设备':'设备列表可能不完整，请到自助服务核对'}</small><div class="scroll">${devices.map((d,i)=>button('device:'+i,icon(/手机|移动|Android|iPhone/i.test(d.kind)?'手机':'设备')+`<span class="grow">${esc(store('device.'+d.id)||d.kind)} · ${esc(d.suffix)}<small class="list">${esc(d.time)}</small></span><small>${d.online?'在线 ':''}${d.bound?'已绑定':''} ›</small>`,'item')).join('')||'暂无设备'}</div>`+bottom;
            if (sub===2) return header+top+fields([['账单合计',money(total('fee'))],['累计流量',traffic(total('gb'))]])+`<div class="scroll">${bills.map(b=>`<div class="list">${line(b.month,money(b.fee))}<small>${esc(b.plan)} · ${traffic(b.gb)}</small></div>`).join('')||'未读取到账单'}</div>`+bottom;
            const months={};
            for(const b of bills) if(b.gb!=null) months[b.month]=(months[b.month]||0)+b.gb;
            const names=Object.keys(months).sort().slice(-12);
            return header+top+fields([['账户余额',account.balance],['已用流量',account.used]])+line('计费方式',account.method)+'</section>'+
                `<section><h3>账单流量 · GB</h3>${names.length?bars(names.map(k=>months[k]),names):'<p class="empty">未读取到账单</p>'}</section>
                <section>${button('sub:1','我的设备<small>在线 '+devices.filter(d=>d.online).length+' 台 · 绑定 '+devices.filter(d=>d.bound).length+' 台　查看 ›</small>','item')}<hr>${button('sub:2','历史账单<small>'+bills.length+' 笔 · '+money(total('fee'))+'　查看 ›</small>','item')}<hr><div class="line">充值与复通 ${link(service,'自助服务')}</div></section><div class="line">${button('clear','清除本次数据')}</div>`;
        }
        const days=[7,14,30], dayLabels=days.map(n=>'近 '+n+' 天');
        const apName=id=>store('ap.'+id)||id;
        function wireless() {
            const cutoff=dayStart(s.now)-(days[period.ap]-1)*86400, aps=new Map();
            for(const r of rows) if(r.bssid && r.ts>=cutoff) {
                if (!aps.has(r.bssid)) aps.set(r.bssid,[]);
                aps.get(r.bssid).push(r);
            }
            const changes=stats.switches.filter(e=>e.ts>=cutoff).reverse();
            return `<section><div class="line"><h3>接入点</h3>${picker('ap','接入点统计范围',dayLabels,period.ap)}</div>
            <div class="scroll">${Array.from(aps,([id,points])=>button('ap:'+id,`<span class="grow">${esc(apName(id))}<small class="list">信道 ${points.at(-1).channel??'—'} · 平均信号 ${num(mean(points.map(r=>r.signal).filter(Number.isFinite)))} % · ${duration(points.reduce((n,r)=>n+r.span,0))}</small></span><small>地点备注 ›</small>`,'item')).join('')||'暂无接入点采样'}</div></section>
            <section><div class="line"><h3>接入点切换</h3><small>${changes.length} 次</small></div><div class="scroll">${changes.map(e=>`<div class="list">${esc(apName(e.from))} → ${esc(apName(e.to))}<small>${stamp(e.ts)}</small></div>`).join('')||'暂无记录'}</div></section>`;
        }
        function overview() {
            const n=days[period.days], today=dayStart(s.now), start=today-(n-1)*86400;
            const dates=Array.from({length:n},(_,i)=>start+i*86400), captions=dates.map(t=>stamp(t).split(' ')[0]);
            const drops=stats.drops.filter(e=>e.ts>=start), groups=patterns(drops);
            const times=stats.restored.filter(e=>e.ts>=start).map(e=>e.duration);
            groups.push(['全部断开　'+drops.length+' 次',drops]);
            const visible=groups[period.pattern]?.[1]||drops;
            let heat='';
            const values=dates.map(t=>{
                const within=r=>r.ts>=t && r.ts<t+86400;
                const d=drops.filter(within), samples=rows.filter(r=>r.ts+r.span>=t && r.ts<t+86400);
                const span=r=>Math.max(0,Math.min(t+86400,r.ts+r.span)-Math.max(t,r.ts));
                switch(period.chart) {
                    case 0:return d.length;
                    case 1:return samples.reduce((n,r)=>n+(r.ip&&r.reachable===false?span(r):0),0);
                    case 2:return stats.events.filter(e=>within(e)&&e.auto).length;
                    case 3:return mean(stats.restored.filter(within).map(e=>e.duration))||0;
                    case 4:return samples.reduce((n,r)=>n+(r.metrics[0]>=300?span(r):0),0);
                    case 5:
                        for(let i=0;i<24;i++) {
                            const v=median(samples.filter(r=>Math.floor((r.ts-t)/3600)===i).map(r=>r.metrics[0]).filter(Number.isFinite));
                            heat+=`<span title="${stamp(t+i*3600)} · ${num(v)} ms" style="${v==null?'':v>=300?'background:#e89736':'background:rgba(35,107,227,'+Math.min(1,.2+v/300)+')'}"></span>`;
                        }
                        return 0;
                }
            });
            return `<section><div class="line">${picker('chart','统计图表',modes,period.chart)}${picker('days','统计范围',dayLabels,period.days)}</div>${summary(start,true)}
            ${heat?'<div class="heat">'+heat+'</div><div class="line"><small>00:00</small><small>04:00</small><small>08:00</small><small>12:00</small><small>16:00</small><small>20:00</small></div>':bars(values,captions)}
            <small>${[1,3,4].includes(period.chart)?'单位为秒 · ':''}${rows.length?'仅统计已保留样本，最早 '+stamp(rows[0].ts):'等待后台监测'}</small><hr>
            ${times.length?`<small>平均恢复 ${duration(mean(times))}　·　最长 ${duration(Math.max(...times))}</small>`:''}
            ${groups.length>1?`<h3>重复规律</h3>${groups.map(([name],i)=>button('pattern:'+i,name,'item'+(period.pattern===i?' on':''))).join('')}`:''}</section>
            <section><div class="line"><h3>断开记录</h3>${button('records','查看回放 ›')}</div><div class="scroll">${visible.slice().reverse().map(e=>button('event:'+stats.events.indexOf(e),stamp(e.ts)+'<small>'+(e.duration?duration(e.duration)+' 后重连':'未记录重连')+'</small>','item')).join('')||'暂无记录'}</div></section>`;
        }
        const reportLine=r=>`${stamp(r.ts)}  ${r.problem||'外网可用'}  网关 ${num(r.metrics[0])} ms  丢包 ${num(r.metrics[2])} %  认证 ${r.account||'—'}  ${r.message}`;
        function records() {
            const today=dayStart(s.now), start=today-[0,1,6,29][period.when]*86400;
            const kinds=['全部类型',...[...new Set(stats.events.map(e=>e.kind))].sort()];
            period.kind=Math.max(0,kinds.indexOf(period.kindName));
            filtered=stats.events.filter(e=>e.ts>=start&&(period.when!==1||e.ts<today)&&(!period.kind||e.kind===kinds[period.kind]));
            const e=filtered.find(x=>x.ts===selected?.ts&&x.kind===selected.kind)||filtered[0];
            selected=e;
            issueList=e?rows.filter(r=>r.ts>=e.ts-60&&r.ts<=e.ts+(e.duration||0)+60):[];
            return `<section><div class="line">${picker('when','记录时间',['今天','昨天','近 7 天','近 30 天'],period.when)}${picker('kind','记录类型',kinds,period.kind)}</div>
            <div class="scroll">${filtered.map((item,i)=>button('pick:'+i,esc(item.kind)+'<small>'+stamp(item.ts)+'</small>','item'+(e===item?' on':''))).join('')||'暂无记录'}</div></section>`+
            (e?`<section><div class="line"><h3>${esc(e.kind)}</h3>${button('repair','报修 ›')}</div><small>${stamp(e.ts)} · ${issueList.length} 条记录</small>
            <div class="scroll">${issueList.map(r=>`<div class="list">${time(r.ts)}　${esc(r.problem||'外网可用')}<small>网关 ${num(r.metrics[0])} ms · 丢包 ${num(r.metrics[2])} % · ${esc(r.action||r.message)}</small></div>`).join('')}</div></section>`:'');
        }
        function statistics() { return segment(['概览','无线','记录'])+[overview,wireless,records][sub](); }
        function settings() {
            return `<section><div class="row"><h3>自动认证账号</h3><b class="end good">${s.saved?(s.config.auth?'已启用':'已保存'):'未设置'}</b>${button('manage','管理')}</div></section>
            <section><h3>通用</h3><div class="line">上联接口 ${button('network',esc(s.config.network)+' ›')}</div><hr>
            <div class="line">开机启动监测 ${toggle('startup','开机启动监测',s.startup)}</div><hr>
            <div class="line">实时网速单位 ${picker('unit','实时网速单位',['MB/s','Mbps'],unit)}</div><hr>
            <div class="line">诊断日志 ${button('log','打开 ↗')}</div></section>
            <section><div class="row"><h3>NaiBox</h3><small>v@NAIBOX_VERSION@</small><span class="end">${button('guide','快速上手')}</span>${link('https://github.com/klay7w/NaiBox','GitHub')}</div></section>`;
        }
        function draw() {
            root.querySelectorAll('nav button').forEach((b,i)=>b.classList.toggle('on',i===page));
            if (!s) return;
            const focus=root.activeElement?.dataset.go;
            const scroll=Array.from(root.querySelectorAll('.scroll'),n=>n.scrollTop);
            const content=[home,accountView,statistics,settings][page]();
            $('main').innerHTML=content;
            root.querySelectorAll('.scroll').forEach((n,i)=>n.scrollTop=scroll[i]||0);
            $('footer').innerHTML=`<span class="dot ${s.running?'good':'warn'}"></span>更新于 ${time(s.now)}<span class="end">后台监测</span>${toggle('enabled','后台监测',s.running)}`;
            if(focus) root.querySelector('[data-go="'+CSS.escape(focus)+'"]')?.focus({preventScroll:true});
        }
        async function refresh() {
            if (reading) return;
            reading=true;
            try {
                const next=await statusRPC(page===0 && openGuide && !document.hidden);
                if (!next.config) throw Error();
                if (s && (s.now>next.now || s.config.network!==next.config.network || next.size<s.size)) { rows=[]; rates=[]; prev=null; }
                if (!prev || !next.link?.connected || next.link.dev!==prev.link?.dev || next.rx<prev.rx || next.tx<prev.tx) rates=[];
                else if (next.now>prev.now && next.rx!=null && prev.rx!=null) {
                    const factor=(unit?8:1)/1000000/(next.now-prev.now);
                    rates.push([(next.rx-prev.rx)*factor,(next.tx-prev.tx)*factor,next.now]);
                    rates=rates.filter(r=>next.now-r[2]<=60);
                }
                prev=next;
                if (!s || s.size!==next.size || s.changed!==next.changed || s.config.network!==next.config.network || s.now>next.now) {
                    let after=rows.at(-1)?.ts||0;
                    for (;;) {
                        const batch=(await historyRPC(after)).rows;
                        rows.push(...batch.filter(r=>r.network===next.config.network));
                        if (batch.length<100 || batch.at(-1).ts<=after) break;
                        after=batch.at(-1).ts;
                    }
                    if (rows.length>4000) rows=rows.slice(-4000);
                    stats=analyze(rows);
                }
                s=next;
                latest=rows.at(-1);
                live=s.running && latest && s.now-latest.ts<=45 && latest.dev===s.link?.dev && latest.ip==s.link?.ip && latest.connected===!!s.link?.connected ? latest : null;
                if (!root.activeElement?.matches('select') && !$('dialog').open) draw();
                error('');
            } catch (_) { error('读取失败，请检查 NaiBox 服务、LuCI 权限和登录状态。'); }
            finally { reading=false; }
        }
        function manage() {
            const secure=location.protocol==='https:';
            modal('自动认证账号',(secure?`<input id="user" inputmode="numeric" placeholder="校园网账号" autocomplete="off"><input id="password" type="password" placeholder="校园网密码" autocomplete="new-password">${button('save','保存并启用自动认证','primary')}<small>密码以明文保存在路由器，仅 root 可读。保存后会开启监测并恢复自动认证。</small>`:'<p>请通过可信的 HTTPS 管理页面设置账号。</p>')+
                (s.saved?button('forget','停用并删除凭据'):'')+'<small class="warn" id="warning"></small>');
        }
        function details() {
            const l=s.link||{};
            modal('连接详情',line('网络',l.connected?'SEU-WLAN':'未连接')+line('接口',l.dev)+line('接入点',l.bssid)+
                line('协议',live?.protocol)+line('接收速率',live?.rxrate?num(live.rxrate/1000)+' Mbps':null)+
                line('发送速率',live?.txrate?num(live.txrate/1000)+' Mbps':null)+line('频率',live?.frequency?live.frequency+' MHz':null)+line('信道',live?.channel)+line('IPv4',l.ip)+line('网关',l.gateway)+line('DNS',l.dns?.join('、')||null)+line('地址分配',l.proto));
        }
        function more() {
            let pause='';
            if(s.saved&&s.config.auth) pause=s.config.until>s.now?button('pause:0','恢复自动认证'):`<div class="row">暂停自动认证 ${[15,30,60].map(n=>button('pause:'+n,n===60?'1 小时':n+' 分钟')).join('')}</div>`;
            modal('SEU-WLAN',button('details','连接详情')+button('check','网络体检')+button('speed','网络测速')+link('https://nic.seu.edu.cn/','校园服务')+pause+(s.link?.connected?button('logout','注销校园网 ↗'):''));
        }
        function check() {
            if(!live) return modal('网络体检','请开启后台监测，等待本次采样完成。');
            modal('网络体检',`<b>${esc(live.problem||'外网可用')}</b><small>采样于 ${time(live.ts)} · 未执行的探测显示为 —</small>`+
                line('无线连接',live.connected?'已连接':'已断开')+line('IPv4',live.ip)+line('网关延迟',num(live.metrics[0])+' ms')+line('校园网认证',live.account==='online'?'在线':live.account==='offline'?'离线':'未确认')+line('外网主站',live.external)+line('备用站点',live.backup)+line('学校主页',live.campus)+line('认证门户',live.portal));
        }
        async function write(key,value='') {
            if (!canWrite) return error('当前 LuCI 账户没有修改权限。');
            if (busy) return;
            busy=true;
            try {
                const response=key==='save'?await save($('#user').value.trim(),$('#password').value):await change(key,String(value));
                if (!response.ok) {
                    const msg=response.error||'操作未完成';
                    if ($('dialog').open && $('#warning')) $('#warning').textContent=msg;
                    else { $('dialog').close(); error(msg); }
                    return;
                }
                $('dialog').close();
                await refresh();
                return true;
            } catch (_) {
                const message='操作未完成，请检查输入、服务状态和权限。';
                if ($('dialog').open && $('#warning')) $('#warning').textContent=message;
                else { $('dialog').close(); error(message); }
            } finally { busy=false; }
        }
        $('dialog').addEventListener('close',()=>{ $('.body').replaceChildren(); draw(); });
        root.addEventListener('change',async ev=>{
            const el=ev.target, key=el.dataset.pick;
            if(el.type==='file') {
                try {
                    const file=el.files[0];
                    if (!file || file.size>1048576) throw Error();
                    const data=JSON.parse(await file.text());
                    if (data.format!=='naibox-1'||!Number.isFinite(data.ts)||typeof data.balance!=='string'||typeof data.used!=='string'||
                        !Array.isArray(data.devices)||!data.devices.every(d=>/^[a-f0-9]{16}$/.test(d?.id))||
                        !Array.isArray(data.bills)||!data.bills.every(b=>/^\d{4}-\d\d$/.test(b?.month)&&[b.fee,b.gb].every(n=>n===null||Number.isFinite(n)))) throw Error();
                    account=data; draw();
                } catch (_) { modal('导入失败','请选择账户工具导出的 JSON 文件。'); }
                el.remove(); return;
            }
            if (!key) return;
            if (key==='unit') { unit=+el.value; rates=[]; store('unit',unit?'Mbps':'MB/s'); }
            else period[key]=+el.value;
            if(key==='kind') period.kindName=el.selectedOptions[0].text;
            if(key==='days') period.pattern=0;
            selected=0; draw();
        });
        root.addEventListener('click',async ev=>{
            const target=ev.target.closest('[data-go]');
            if(!target || busy || (!s && !target.dataset.go.startsWith('nav:'))) return;
            const [key,...args]=target.dataset.go.split(':'), id=args.join(':'), i=+id;
            switch(key) {
                case 'nav': return go(i);
                case 'sub': return go(page,i);
                case 'close': return $('dialog').close();
                case 'guide': case 'dismiss': openGuide=key==='guide'; store('guide',openGuide?'show':'hide'); return go(0);
                case 'pattern': period.pattern=i; return draw();
                case 'metric': metric=metric===i?-1:i; return draw();
                case 'records': case 'event': period.when=3; period.kindName=null; selected=stats.events[i]; page=2; sub=2; return draw();
                case 'pick': selected=filtered[i]; return draw();
                case 'repair': {
                    const text='SEU-WLAN 网络报修 · '+selected.kind+'\n'+issueList.map(reportLine).join('\n');
                    return modal('报修',button('copy','复制脱敏描述')+button('report','导出脱敏报告')+
                        link('https://nic.seu.edu.cn/info/1098/2014.htm','网络报修')+'<pre class="scroll">'+esc(text)+'</pre>');
                }
                case 'copy':
                    try { await navigator.clipboard.writeText($('.body pre').textContent); target.textContent='已复制'; }
                    catch (_) { target.textContent='请手动复制下方内容'; }
                    return;
                case 'report': return download('NaiBox-report.txt',$('.body pre').textContent);
                case 'log': return modal('诊断日志',button('export','导出脱敏日志')+'<pre class="scroll">'+esc(rows.slice(-100).reverse().map(reportLine).join('\n')||'暂无记录')+'</pre>');
                case 'export': return download('NaiBox-log.txt',rows.map(reportLine).join('\n'));
                case 'import': {
                    const file=document.createElement('input'); file.type='file'; file.accept='.json'; file.hidden=true; root.append(file); file.click(); return;
                }
                case 'clear': account=null; return go(1);
                case 'device': case 'ap': {
                    const pref=key+'.'+(key==='ap'?id:account.devices[i].id);
                    const note=prompt(key==='ap'?'地点备注':'设备备注',store(pref)||'');
                    if(note!==null) store(pref,note.trim().slice(0,48));
                    return draw();
                }
                case 'manage': return manage();
                case 'more': return more();
                case 'details': return details();
                case 'check': return check();
                case 'speed': return modal('网络测速','<small>按需测速会消耗流量</small>'+link('https://speed.seu.edu.cn/','校内测速')+link('https://speed.cloudflare.com/','外网测速 · Cloudflare'));
                case 'wifi': return window.open(L.url('admin/network/wireless'),'_blank','noopener');
                case 'save': if(location.protocol==='https:') return write('save'); return;
                case 'forget': if(confirm('停用自动认证并删除保存的校园网凭据？')) return write(key); return;
                case 'network': {
                    const name=prompt('SEU-WLAN 所绑定的逻辑接口名',s.config.network);
                    if(name && name!==s.config.network) return write(key,name.trim());
                    return;
                }
                case 'connect':
                    if(s.link.connected&&!confirm('断开后，使用此上联的设备都会离线。手动连接前暂停重连，确定断开？')) return;
                    return write(s.link.connected?'disconnect':'connect',s.link.dev);
                case 'logout':
                    if(confirm('自动认证至少暂停 30 分钟，前往学校页面确认注销？') && await write('pause',30)) location.assign(portal);
                    return;
                case 'pause': return write(key,id);
                case 'auth': if(!s.saved) return manage(); return write(key,+!s.config.auth);
                case 'enabled': return write(key,+!s.running);
                case 'reconnect': return write(key,+!s.config.reconnect);
                case 'startup': return write(key,+!s.startup);
            }
        });
        poll.add(refresh,3);
        refresh();
        return host;
    }
});
