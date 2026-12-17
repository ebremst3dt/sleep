// The keyboard shortcuts, which the bar at the bottom shows. The ones that Explorer has
// too are the same there. Typing in a field never triggers one; Escape leaves it.
import { tick } from 'svelte';
import { clusters } from './clusters.svelte';
import { inbox } from './inbox.svelte';
import { go, onRoles, openTab, router, tabsFor } from './router.svelte';
import { session } from './session.svelte';
import { theme } from './theme.svelte';

export interface Shortcut {
	key: string;
	label: string; // what it does next
	run: () => void;
}

class Keys {
	// The roles in the list, as they are filtered: what the arrow keys step through.
	listed = $state.raw<string[]>([]);
	treeFills = $state(false); // the access tree fills the window
	guideOpen = $state(false); // the guide to Pome notation
	advancedOpen = $state(false); // the pane under Roles where a request is written

	readonly shortcuts: Shortcut[] = $derived.by(() => {
		const found: Shortcut[] = [];
		if (this.hasTabs) {
			if (router.view === 'roles' && router.role) {
				found.push({
					key: 'm',
					label: this.treeFills ? 'minimize tree' : 'maximize tree',
					run: () => (this.treeFills = !this.treeFills)
				});
			}
			found.push(
				{ key: '/', label: 'search', run: () => void this.#search() },
				{ key: 'c', label: 'create role', run: () => go('new') }
			);
			if (onRoles() && inbox.cart) {
				found.push({
					key: 'a',
					label: this.advancedOpen ? 'close advanced' : 'advanced',
					run: () => (this.advancedOpen = !this.advancedOpen)
				});
			}
		}
		if (session.me) {
			found.push({ key: 'p', label: 'pome notation', run: () => (this.guideOpen = true) });
		}
		if (session.devUsers.length) {
			found.push({ key: 'u', label: 'next user', run: () => void this.#nextUser() });
		}
		found.push({
			key: 't',
			label: theme.dark ? 'light theme' : 'dark theme',
			run: () => theme.toggle()
		});
		return found;
	});

	get hasTabs() {
		return clusters.all.length > 0 && session.me !== null;
	}

	get stepsThroughRoles() {
		return onRoles() && this.listed.length > 0;
	}

	handle(event: KeyboardEvent) {
		if (event.defaultPrevented || event.metaKey || event.ctrlKey || event.altKey) return;
		if (document.querySelector('dialog[open]')) return;
		const target = event.target instanceof HTMLElement ? event.target : null;
		if (target?.matches('select, textarea, input:not([type=checkbox], [type=radio])')) {
			if (event.key === 'Escape') target.blur();
			return;
		}
		if (event.key === 'Escape' && (inbox.cartOpen || this.treeFills || this.advancedOpen)) {
			// One thing at a time, from the top.
			if (inbox.cartOpen) inbox.cartOpen = false;
			else if (this.treeFills) this.treeFills = false;
			else this.advancedOpen = false;
			return;
		}
		if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
			// Between radio buttons the arrows already have a meaning.
			if (!this.stepsThroughRoles || target?.matches('[type=radio]')) return;
			event.preventDefault();
			this.#step(event.key === 'ArrowDown' ? 1 : -1);
			return;
		}
		if (event.key === 'ArrowLeft' || event.key === 'ArrowRight') {
			if (!this.hasTabs || event.repeat || target?.matches('[type=radio]')) return;
			event.preventDefault();
			openTab(tabsFor(session.me?.admin ?? false), event.key === 'ArrowRight' ? 1 : -1);
			return;
		}
		const shortcut = this.shortcuts.find(({ key }) => key === event.key);
		if (!shortcut || event.repeat) return;
		event.preventDefault();
		shortcut.run();
	}

	#step(by: number) {
		const at = this.listed.indexOf(router.role);
		const last = this.listed.length - 1;
		const to = at < 0 ? (by > 0 ? 0 : last) : Math.min(last, Math.max(0, at + by));
		const name = this.listed[to];
		if (name && name !== router.role) go('roles', name);
	}

	async #search() {
		if (!document.querySelector('[data-search]')) {
			go('roles', router.role);
			// The address changes first, and then the page.
			await new Promise((resolve) => addEventListener('hashchange', resolve, { once: true }));
			await tick();
		}
		document.querySelector<HTMLInputElement>('[data-search]')?.focus();
	}

	async #nextUser() {
		const at = session.devUsers.findIndex((user) => user.id === session.me?.id);
		const next = session.devUsers[(at + 1) % session.devUsers.length];
		if (next) await session.actAs(next.id);
	}
}

export const keys = new Keys();
