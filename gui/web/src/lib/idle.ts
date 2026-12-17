// Tells when nobody has used the app for a while. Every tab of the app counts, so that
// someone who works in one of them is not logged out by another.
const LAST_ACTIVE = 'pomegrant_last_active';
const ACTIVITY = ['pointermove', 'pointerdown', 'keydown', 'wheel', 'touchstart'] as const;

export class Idle {
	#stop: (() => void) | null = null;

	constructor(
		readonly minutes: number,
		readonly onIdle: () => void
	) {}

	// Also true when it was the computer that slept, or the tab that was closed.
	get passed() {
		const last = Number(localStorage.getItem(LAST_ACTIVE) ?? Date.now());
		return Date.now() - last >= this.minutes * 60_000;
	}

	// Someone has just logged in.
	restart() {
		localStorage.setItem(LAST_ACTIVE, String(Date.now()));
	}

	watch() {
		this.#stop?.();
		let saved = 0;
		// It is checked first: what wakes the computer must not count as activity.
		const check = () => {
			if (!this.passed) return true;
			this.stop();
			this.onIdle();
			return false;
		};
		const active = () => {
			if (Date.now() - saved < 1000 || !check()) return;
			saved = Date.now();
			this.restart();
		};
		const timer = setInterval(check, 5000);
		for (const each of ACTIVITY) addEventListener(each, active, { capture: true, passive: true });
		// Not when the page is on its way out: a logout would be cut off.
		const shown = () => document.visibilityState === 'visible' && check();
		document.addEventListener('visibilitychange', shown);
		this.#stop = () => {
			clearInterval(timer);
			for (const each of ACTIVITY) removeEventListener(each, active, { capture: true });
			document.removeEventListener('visibilitychange', shown);
		};
		active();
	}

	stop() {
		this.#stop?.();
		this.#stop = null;
	}
}
