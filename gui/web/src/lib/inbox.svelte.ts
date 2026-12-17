// The cart and the requests, which the header counts. Both cover every cluster.
import { getCart, getRequests } from './api';
import type { Change, RoleRequest } from './types';

class Inbox {
	cart = $state.raw<Change[] | null>(null); // null = not loaded yet
	added = $state(0); // how many times something was added: the symbol pulses for each
	cartOpen = $state(false); // the box under the cart symbol
	// The title and the reason of a request that went back to the cart.
	words = $state.raw({ title: '', motivation: '' });
	written = $state(''); // in Pome notation, and not added yet
	requests = $state.raw<RoleRequest[] | null>(null); // the latest first
	// How many have something that the user may decide.
	readonly waiting = $derived((this.requests ?? []).filter(({ changes }) => changes.some(mayDecide)).length);

	#load = 0;

	async load() {
		const load = ++this.#load;
		this.cart = this.requests = null;
		this.written = '';
		this.words = { title: '', motivation: '' };
		const [cart, requests] = await Promise.all([getCart(), getRequests()]);
		// Not when another user was chosen in the meantime.
		if (load === this.#load) [this.cart, this.requests] = [cart, requests];
	}

	async refresh() {
		const load = this.#load;
		const [cart, requests] = await Promise.all([getCart(), getRequests()]);
		if (load === this.#load) [this.cart, this.requests] = [cart, requests];
	}
}

// approving: it was interrupted, and is to be approved again.
export const isUndecided = ({ status }: Change) => status === 'pending' || status === 'approving';
export const mayDecide = (change: Change) => isUndecided(change) && change.decidable;
export const isOpen = (request: RoleRequest) => request.changes.some(isUndecided);

export type RequestStatus = 'waiting' | 'approved' | 'partly' | 'rejected' | 'withdrawn';
export function statusOf(request: RoleRequest): RequestStatus {
	if (isOpen(request)) return 'waiting';
	const approved = approvedIn(request);
	if (approved === request.changes.length) return 'approved';
	if (approved) return 'partly';
	return request.changes.some(({ status }) => status === 'rejected') ? 'rejected' : 'withdrawn';
}
export const approvedIn = (request: RoleRequest) =>
	request.changes.filter((change) => change.status === 'approved').length;

// A request is put away some days after its last decision.
export const ARCHIVE_DAYS = 7;
export function isArchived(request: RoleRequest): boolean {
	if (isOpen(request)) return false;
	const decided = request.changes.map(({ decided_at }) => Date.parse(decided_at ?? ''));
	return Math.max(...decided) < Date.now() - ARCHIVE_DAYS * 86_400_000;
}

export const inbox = new Inbox();
