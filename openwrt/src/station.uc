'use strict';
import * as fs from 'fs';
import { connect } from 'ubus';
import { cursor } from 'uci';

export const credentials = '/etc/naibox.credentials';
export const paused = '/etc/naibox.paused';
export const history = '/var/run/naibox.log';
export const hold = '/var/run/naibox.hold';
export const bus = connect();

export function settings() {
	let c = cursor().get_all('naibox', 'main') || {};
	return { network: c.network || 'wwan', enabled: c.enabled == '1',
		auth: c.auth != '0', reconnect: c.reconnect != '0', until: int(c.until || 0) };
}

function control(dev, command) {
	return bus.call('wpa_supplicant.' + dev, 'control', { command })?.result;
}

// Never reset the radio or select another network on a shared device.
export function link(network) {
	let net = bus.call('network.interface.' + network, 'status');
	if (!net?.autostart) return null;
	let radios = bus.call('network.wireless', 'status');
	if (!radios) return null;
	let dev;
	for (let _, radio in radios) {
		if (!radio.up || radio.disabled) continue;
		for (let iface in radio.interfaces) {
			let c = iface.config;
			if (c.disabled || c.mode != 'sta' || c.ssid != 'SEU-WLAN' ||
			    length(c.network) != 1 || c.network[0] != network) continue;
			if (dev) return null;
			dev = iface.ifname;
		}
	}
	if (!dev || !match(dev, /^[a-zA-Z0-9_.-]+$/) || (net.l3_device && net.l3_device != dev)) return null;
	let status = split(control(dev, 'STATUS') || '', '\n');
	if (!('wpa_state=COMPLETED' in status)) {
		if ('wpa_state=DISCONNECTED' in status || 'wpa_state=SCANNING' in status)
			return { dev, connected: false };
		return null;
	}
	if (!('ssid=SEU-WLAN' in status)) return null;
	let ip = net['ipv4-address']?.[0]?.address;
	let gateway;
	for (let route in net.route)
		if (route.target == '0.0.0.0' && match(route.nexthop || '', /^[0-9.]+$/)) gateway = route.nexthop;
	return { dev, connected: true, gateway, dns: net['dns-server'], proto: net.proto,
		bssid: match(join('\n', status), /bssid=([a-fA-F0-9:]{17})/)?.[1], ip: net.up && net.l3_device == dev && ip && match(ip, /^[0-9.]+$/) ? ip : null };
}

export function stationCommand(dev, command) {
	let profiles = split(control(dev, 'LIST_NETWORKS') || '', '\n');
	return length(profiles) == 2 && split(profiles[1], '\t')[1] == 'SEU-WLAN' &&
		control(dev, command) == 'OK';
}

export function curl(l) {
	return '/usr/bin/curl -q -4 -s --noproxy "*" -m 4 --max-filesize 65536 --interface ifhost!' + l.dev + '!' + l.ip;
}

export function get(l, url, key, row) {
	let f = fs.popen(curl(l) + " -w '%{http_code}' '" + url + "'", 'r');
	if (!f) return null;
	let body = f.read('all');
	let error = f.close();
	row[key] = error ? 'curl-' + error : substr(body || '', -3);
	if (row[key] != '200') return null;
	return trim(substr(body, 0, length(body) - 3));
}

export function account(l, row) {
	let data = get(l, 'https://w.seu.edu.cn/drcom/chkstatus?callback=seucheck', 'portal', row);
	let m = data && match(data, /^seucheck[(](.*)[)];?$/);
	if (!m) return null;
	try {
		let value = json(m[1]).result;
		if (value === 0 || value === '0') return 'offline';
		if (value === 1 || value === '1') return 'online';
	} catch (e) {}
	return null;
}
