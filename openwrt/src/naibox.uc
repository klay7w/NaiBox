#!/usr/bin/ucode
'use strict';

import * as fs from 'fs';
import { bus, settings, link, stationCommand, curl, get, account, history, hold, paused, credentials } from 'naibox.station';

const attempt = '/etc/naibox.last';
let previous, last, stalled, reconnect = 0, row, first = true;
signal('TERM', () => exit(0));

function login(l) {
	let st = fs.lstat(credentials);
	if (st?.type != 'file' || st.uid != 0 || st.mode != 0600 || st.size > 1024)
		return 'Missing or unsafe /etc/naibox.credentials (root, 0600)';
	let lines = split(fs.readfile(credentials) || '', '\n');
	if (length(lines) == 3 && lines[2] == '') pop(lines);
	if (length(lines) != 2 || !match(lines[0], /^[0-9]+$/) || !lines[1] || match(lines[1], /[[:cntrl:]]/))
		return 'Invalid credentials file';
	// Keep both credentials off argv and suppress all portal responses and URLs.
	if (!fs.writefile(paused, '1')) return 'Unable to pause safely';
	if (!fs.writefile(attempt, '' + time())) return 'Unable to record login attempt';
	let pipe = fs.popen(curl(l) + ' -o /dev/null -G -K - ' +
		"'https://w.seu.edu.cn:804/eportal/portal/login?callback=dr1003&login_method=1&is_base64encode=0" +
		'&wlan_user_ip=' + l.ip + '&wlan_user_mac=000000000000&wlan_vlan_id=1' +
		"&jsVersion=4.5.1&terminal_type=1&lang=zh-cn&operate=portal_login&business_type=1'", 'w');
	if (pipe) {
		pipe.write('data-urlencode = "user_account=,0,' + lines[0] + '"\n');
		pipe.write('data-urlencode = ' + sprintf('%J', 'user_password=' + lines[1]) + '\n');
		pipe.close();
	}
	return 'Login attempted, paused until online or manually reset';
}

function ping(l) {
	if (!l.gateway) return [];
	let p = fs.popen('ping -n -I ' + l.dev + ' -c 3 -W 1 ' + l.gateway + ' 2>/dev/null');
	if (!p) return [];
	let output = p.read('all');
	p.close();
	if (index(output, '3 packets transmitted') < 0) return [];
	let values = map(match(output, /time[=<]([0-9.]+) ms/g) || [], m => +m[1]);
	while (length(values) < 3) push(values, null);
	return values;
}

function recover(l, now) {
	let cfg = settings();
	if (!cfg.enabled || cfg.network != row.network || !cfg.reconnect || fs.access(hold) || now < reconnect)
		return 'Waiting for association or IPv4';
	let fresh = link(row.network);
	if (fresh?.dev != l.dev || fresh.ip != l.ip || fresh.connected != l.connected) return 'Uplink changed';
	reconnect = now + 300;
	if (l.connected && !l.ip) {
		bus.call('network.interface.' + row.network, 'renew');
		return 'Requested IPv4 renewal';
	}
	if (!stationCommand(l.dev, 'REASSOCIATE')) return 'Cannot safely reassociate';
	row.action = '开始自动重连';
	return 'Requested SEU-WLAN reassociation';
}

function check() {
	let before = previous;
	previous = null;
	let cfg = settings(), now = clock(true)[0];
	let l = link(cfg.network);
	row = { network: cfg.network, dev: l?.dev, connected: !!l?.connected };
	if (!l?.connected || fs.access(hold)) stalled = null;
	if (!l) return 'Waiting for SEU-WLAN station';
	if (fs.access(hold)) return 'Manually disconnected';
	if (!l.ip) {
		previous = l;
		if (l.connected) {
			if (stalled?.dev != l.dev || stalled.ip || now - stalled.seen > 45)
				stalled = { dev: l.dev, since: now };
			stalled.seen = now;
			if (now - stalled.since < 60) return 'Waiting for association or IPv4';
		}
		if (before?.dev != l.dev || before.ip || before.connected != l.connected)
			return 'Waiting for association or IPv4';
		return recover(l, now);
	}
	row.ip = l.ip;
	row.bssid = l.bssid;
	let wifi = bus.call('iwinfo', 'info', { device: l.dev });
	row.channel = wifi?.channel;
	row.frequency = wifi?.frequency;
	if (l?.bssid) {
		let stations = bus.call('iwinfo', 'assoclist', { device: l.dev });
		for (let peer in stations?.results) {
			if (lc(peer.mac) != lc(l.bssid)) continue;
			row.rxrate = peer.rx?.rate;
			row.txrate = peer.tx?.rate;
			row.seconds = peer.connected_time;
			for (let mode, name in { eht: '802.11be', he: '802.11ax', vht: '802.11ac', ht: '802.11n' }) {
				if (!peer.rx?.[mode] && !peer.tx?.[mode]) continue;
				row.protocol = name;
				break;
			}
		}
	}
	if (wifi?.quality_max) row.signal = int(100 * wifi.quality / wifi.quality_max);
	row.gateway = l.gateway;
	row.probes = ping(l);
	let state = account(l, row);
	row.account = state || 'unknown';
	row.reachable = get(l, 'http://www.msftconnecttest.com/connecttest.txt', 'external', row) == 'Microsoft Connect Test';
	if (!row.reachable) {
		row.reachable = get(l, 'https://www.baidu.com/robots.txt', 'backup', row) != null;
		get(l, 'https://www.seu.edu.cn/', 'campus', row);
	}
	let current = link(cfg.network);
	if (current?.ip != l.ip || current.dev != l.dev) return 'Uplink changed';
	let failed = !row.reachable && (!l.gateway || (length(row.probes) == 3 && !length(filter(row.probes, v => v != null))));
	for (let k in ['portal', 'external', 'backup', 'campus'])
		failed = failed && row[k] in ['curl-6', 'curl-7', 'curl-28'];
	if (!failed) stalled = null;
	else if (stalled?.dev != l.dev || stalled.ip != l.ip || now - stalled.seen > 45)
		stalled = { dev: l.dev, ip: l.ip, since: now, seen: now };
	else {
		stalled.seen = now;
		if (now - stalled.since >= 60 && now >= reconnect && cfg.reconnect) return recover(l, now);
	}
	if (state == 'online') {
		if (fs.lstat(paused) && !fs.unlink(paused)) return 'Online, unable to clear pause';
		return row.reachable ? 'Online' : 'Online, external check failed';
	}
	if (!state) return 'Unknown portal status';
	if (row.reachable) return 'Internet reachable';
	if (!cfg.auth || !fs.lstat(credentials) || cfg.until > time() || fs.lstat(paused)) return 'Login paused';
	if (time() - int(fs.readfile(attempt) || 0) < 300) return 'Login cooldown';
	if (before?.ip != l.ip || before.dev != l.dev) {
		previous = l;
		return 'Confirming offline';
	}
	if (account(l, row) != 'offline') return 'Login cancelled, portal status changed';
	current = link(cfg.network);
	cfg = settings();
	if (current?.ip != l.ip || current.dev != l.dev || cfg.network != row.network || !cfg.enabled ||
	    !cfg.auth || cfg.until > time() || fs.access(hold) || fs.access(paused)) return 'Uplink changed';
	let result = login(l);
	if (index(result, 'Login attempted') == 0) row.action = '开始自动认证';
	return result;
}

while (true) {
	let message = check();
	if (last != message) {
		print(message + '\n');
		fs.stdout.flush();
	}
	last = message;
	row.ts = time();
	row.message = message;
	if (first) row.start = true;
	first = false;
	// Keep samples in RAM. Rotate before an unattended router runs out of space.
	if (fs.stat(history)?.size > 524288) fs.rename(history, history + '.1');
	let file = fs.open(history, 'a', 0600);
	if (file) {
		file.write(sprintf('%J\n', row));
		file.close();
	}
	sleep(row.account == 'offline' && !row.reachable ? 4000 : 10000);
}
