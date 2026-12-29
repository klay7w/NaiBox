'use strict';
import * as fs from 'fs';
import { cursor } from 'uci';
import { init_action, init_enabled } from 'luci.sys';
import { bus, settings, link, stationCommand, account, history, hold, paused, credentials } from 'naibox.station';

// During setup only, share one read-only portal check across polling tabs.
let probe;
function status(request) {
	let cfg = settings(), l = link(cfg.network);
	let svc = bus.call('service', 'list', { name: 'naibox' });
	let running = !!svc?.naibox?.instances?.instance1?.running;
	let guide = request.args.guide && !running && l?.ip && !fs.access(hold);
	if (!l?.ip || running || l.ip != probe?.ip || l.dev != probe?.dev || l.bssid != probe?.bssid)
		probe = null;
	if (guide && (!probe || clock(true)[0] >= probe.until)) {
		let state = account(l, {});
		probe = { dev: l.dev, ip: l.ip, bssid: l.bssid, state, until: clock(true)[0] + 12 };
	}
	let counters = l?.connected ? bus.call('network.device', 'status', { name: l.dev })?.statistics : null;
	return {
		config: cfg, running, guideAccount: guide ? probe.state : null,
		startup: !!init_enabled('naibox'), saved: !!fs.lstat(credentials),
		paused: !!fs.lstat(paused), held: !!fs.lstat(hold), link: l, now: time(),
		rx: counters?.rx_bytes, tx: counters?.tx_bytes,
		size: fs.stat(history)?.size || 0, changed: fs.stat(history)?.mtime || 0
	};
}

// Limit each RPC reply and fetch only new samples during polling.
function samples(request) {
	let rows = [], after = request.args.after || 0;
	for (let path in [history + '.1', history]) {
		if ((fs.stat(path)?.mtime || 0) <= after) continue;
		let file = fs.open(path);
		if (!file) continue;
		let line;
		while ((line = file.read('line')) != null) {
			try {
				let r = json(line);
				if (r.ts > after) push(rows, r);
			} catch (e) { continue; }
			if (length(rows) == 100) break;
		}
		file.close();
		if (length(rows) == 100) break;
	}
	return { rows };
}

function configure(key, value) {
	let c = cursor();
	if (!c.set('naibox', 'main', key, '' + value)) return { error: '无法保存设置' };
	let start = (key == 'auth' || key == 'reconnect') && value == '1' && !settings().enabled;
	if ((start && !c.set('naibox', 'main', 'enabled', '1')) || !c.commit('naibox'))
		return { error: '无法保存设置' };
	if (start || key == 'enabled' || key == 'network') {
		if (init_action('naibox', 'restart') != 0) return { error: '监测服务未能重启' };
	}
	return { ok: true };
}

function change(request) {
	let key = request.args.key, value = request.args.value;
	if (key == 'network' && match(value, /^[A-Za-z0-9_]{1,31}$/) && cursor().get('network', value) == 'interface') {
		if (fs.access(hold)) return { error: '请先恢复手动断开的接口' };
		return configure(key, value);
	}
	if (key == 'pause' && value in ['0', '15', '30', '60'])
		return configure('until', value == '0' ? 0 : max(settings().until, time() + int(value)*60));
	if (key == 'forget') {
		if (fs.lstat(credentials) && !fs.unlink(credentials)) return { error: '凭据删除失败' };
		fs.unlink(paused);
		return configure('auth', 0);
	}
	if (key == 'connect' || key == 'disconnect') {
		let l = link(settings().network);
		if (!l || l.dev != value || !!l.connected != (key == 'disconnect')) return { error: '无线状态已变化' };
		if (key == 'disconnect' && !fs.writefile(hold, '1')) return { error: '不能暂停重连' };
		let ok = stationCommand(l.dev, key == 'disconnect' ? 'DISCONNECT' : 'REASSOCIATE');
		if (ok == (key == 'connect')) fs.unlink(hold);
		return ok ? { ok: true } : { error: '请检查无线连接和已保存的配置' };
	}
	if (value in ['0', '1']) {
		if (key == 'startup') return init_action('naibox', value == '1' ? 'enable' : 'disable') == 0 ?
			{ ok: true } : { error: '开机启动设置失败' };
		if (key in ['enabled', 'auth', 'reconnect']) return configure(key, value);
	}
	return { error: '请检查接口名和设置' };
}

function save(request) {
	let a = request.args;
	if (!match(a.user || '', /^[0-9]+$/) || !a.password || match(a.password, /[[:cntrl:]]/) ||
	    length(a.user) + length(a.password) > 1022) return { error: '请填写一卡通号和密码' };
	let tmp = credentials + '.new';
	fs.unlink(tmp);
	let f = fs.open(tmp, 'wx', 0600);
	if (!f) return { error: '无法创建凭据文件' };
	let data = a.user + '\n' + a.password + '\n';
	let written = f.write(data);
	if (!f.close() || written != length(data) || !fs.rename(tmp, credentials)) {
		fs.unlink(tmp);
		return { error: '保存凭据失败' };
	}
	fs.unlink(paused);
	let c = cursor();
	if (!c.set('naibox', 'main', 'auth', '1') || !c.set('naibox', 'main', 'until', '0') ||
	    !c.set('naibox', 'main', 'enabled', '1') || !c.commit('naibox') || init_action('naibox', 'restart') != 0)
		return { error: '凭据已保存，请检查监测服务' };
	return { ok: true };
}

return { naibox: {
	status: { args: { guide: false }, call: status }, history: { args: { after: 0 }, call: samples },
	change: { args: { key: '', value: '' }, call: change },
	save: { args: { user: '', password: '' }, call: save }
} };
