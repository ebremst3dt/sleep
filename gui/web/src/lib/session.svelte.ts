// Who is using the app. With Keycloak, whoever logged in: the authorization code
// flow with PKCE, where the library also renews the token before it runs out.
// Working locally, whichever dev user is chosen at the bottom of the page.
import { UserManager } from 'oidc-client-ts';
import { ApiError, getConfig, getMe, setIdentity, signOut } from './api';
import { Idle } from './idle';
import { router } from './router.svelte';
import type { User } from './types';

const DEV_USER = 'pomegrant_dev_user';
const DEV_SESSION = 'pomegrant_dev_session'; // '' = logged out
const WAS_IDLE = 'pomegrant_was_idle';

class Session {
	loaded = $state(false);
	me = $state<User | null>(null);
	devUsers = $state<User[]>([]);
	// Whether a role can be allowed to create catalogs.
	createCatalogs = $state(false);
	error = $state('');
	// The login ran out while the app was open. What is on the screen stays, so that
	// an edit is not lost.
	expired = $state(false);
	canLogIn = $state(false); // not until a logout is finished
	// They were logged out because they did nothing for this long.
	wasIdle = $state(false);
	idleMinutes = $state(0);
	// Access that is given now cannot last longer than this.
	latestEnd = $state('');

	#manager: UserManager | null = null;
	#token: string | null = null;
	#idle: Idle | null = null;

	async start() {
		try {
			const config = await getConfig();
			this.devUsers = config.dev_users;
			this.createCatalogs = config.create_catalogs;
			this.idleMinutes = config.idle_minutes;
			this.latestEnd = config.latest_end;
			this.#idle = new Idle(config.idle_minutes, () => void this.#end(true));
			// From before Keycloak sent them back here.
			this.wasIdle = sessionStorage.getItem(WAS_IDLE) !== null;
			sessionStorage.removeItem(WAS_IDLE);
			if (config.issuer && config.client_id) {
				await this.#startKeycloak(config.issuer, config.client_id);
			} else {
				await this.#startDev();
			}
		} catch (error) {
			this.error = text(error);
		}
		this.loaded = true;
	}

	async #startDev() {
		this.canLogIn = true;
		setIdentity((): Record<string, string> => {
			const id = localStorage.getItem(DEV_USER);
			const session = localStorage.getItem(DEV_SESSION);
			return {
				...(id ? { 'X-Dev-User': id } : {}),
				...(session ? { 'X-Dev-Session': session } : {})
			};
		});
		const session = localStorage.getItem(DEV_SESSION);
		if (session === null) await this.#devLogin();
		else if (session) await this.#enter();
	}

	async #devLogin() {
		// Not randomUUID, which a page without https does not have.
		const made = crypto.getRandomValues(new Uint32Array(4)).join('-');
		localStorage.setItem(DEV_SESSION, `dev-${made}`);
		this.#idle?.restart();
		await this.#enter();
	}

	async #startKeycloak(issuer: string, clientId: string) {
		const manager = new UserManager({
			authority: issuer,
			client_id: clientId,
			redirect_uri: `${location.origin}/`,
			post_logout_redirect_uri: `${location.origin}/`,
			scope: 'openid profile email'
		});
		this.#manager = manager;
		this.canLogIn = true;
		setIdentity((): Record<string, string> =>
			this.#token ? { Authorization: `Bearer ${this.#token}` } : {}
		);
		manager.events.addUserLoaded((user) => {
			this.#token = user.access_token;
			this.expired = false;
		});
		manager.events.addAccessTokenExpired(() => {
			this.expired = true;
		});

		const query = new URLSearchParams(location.search);
		if (query.has('state') && (query.has('code') || query.has('error'))) {
			let back = '';
			try {
				const user = await manager.signinCallback();
				if (typeof user?.state === 'string') back = user.state;
				if (user) this.#idle?.restart();
			} finally {
				history.replaceState(null, '', `/${back}`);
				window.dispatchEvent(new HashChangeEvent('hashchange'));
			}
		}
		const user = await manager.getUser();
		if (!user) return; // the login page is shown
		this.#token = user.access_token;
		if (user.expired && !this.#idle?.passed) return;
		try {
			await this.#enter();
		} catch (error) {
			if (!(error instanceof ApiError && error.status === 401)) throw error;
		}
	}

	// Shows the app, unless nobody has used it for too long since it was last open.
	async #enter() {
		if (this.#idle?.passed) return await this.#end(true);
		this.me = await getMe();
		this.wasIdle = false;
		this.#idle?.watch();
	}

	async login() {
		this.error = '';
		try {
			if (this.#manager) await this.#manager.signinRedirect({ state: location.hash });
			else await this.#devLogin();
		} catch (error) {
			this.error = text(error);
		}
	}

	async logout() {
		if (router.unsaved && !confirm('Leave without saving your changes?')) return;
		await this.#end(false);
	}

	async #end(idle: boolean) {
		this.#idle?.stop();
		// Nothing is left on the screen, also if what follows takes a while or fails.
		router.unsaved = false;
		this.me = null;
		this.canLogIn = false;
		this.expired = false;
		this.wasIdle = idle;
		// Logging out is never held up by the audit.
		await signOut(idle).catch(() => {});
		if (!this.#manager) {
			localStorage.setItem(DEV_SESSION, '');
			this.canLogIn = true;
			return;
		}
		if (idle) sessionStorage.setItem(WAS_IDLE, 'yes');
		try {
			await this.#manager.signoutRedirect();
		} catch (error) {
			await this.#manager.removeUser();
			this.error = text(error);
			this.canLogIn = true;
		}
		this.#token = null;
	}

	async actAs(id: string) {
		// The page is made again for the other user.
		if (router.unsaved && !confirm('Leave without saving your changes?')) return;
		try {
			if (this.me) await signOut(false);
			localStorage.setItem(DEV_USER, id);
			await this.#devLogin();
		} catch (error) {
			this.error = text(error);
		}
	}
}

// How long it says that something went well, in milliseconds.
export const DONE_SHOWN = 3000;

export const text = (error: unknown) =>
	error instanceof Error ? error.message : String(error);

export const session = new Session();
