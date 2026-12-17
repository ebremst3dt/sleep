<script lang="ts">
	import { untrack, type Snippet } from 'svelte';
	import { deleteRole, getRoles, putInCart, saveRole } from '../lib/api';
	import { clusters } from '../lib/clusters.svelte';
	import { granters } from '../lib/granters.svelte';
	import { inbox } from '../lib/inbox.svelte';
	import {
		catalogAccess,
		changesTo,
		describe,
		differsOtherwise,
		hasEnded,
		join,
		leave,
		membersOf,
		effectiveRoles,
		sameRole,
		schemaAccess,
		suggestedEnd,
		untilOf,
		withChanges
	} from '../lib/roles';
	import { keys } from '../lib/keys.svelte';
	import { LONGEST_NAME, names } from '../lib/names.svelte';
	import { people } from '../lib/people.svelte';
	import { href, router } from '../lib/router.svelte';
	import { DONE_SHOWN, session, text } from '../lib/session.svelte';
	import type { Role, User } from '../lib/types';
	import AccessFields from './AccessFields.svelte';
	import Members from './Members.svelte';
	import RolePicker from './RolePicker.svelte';
	import TreeText from './TreeText.svelte';
	import UntilField from './UntilField.svelte';

	interface Props {
		cluster: string;
		role: Role; // as it is saved, or the start of a new one
		isNew: boolean;
		where?: Snippet; // chooses the cluster of a new role
		roles: Role[]; // of that cluster
		me: User;
		onchanged: (roles: Role[]) => void;
	}
	let { cluster, role, isNew, where, roles, me, onchanged }: Props = $props();

	const inCart = $derived(
		isNew ? [] : (inbox.cart ?? []).filter((change) => change.role === role.name)
	);
	// The form is made again for each role, so it starts from the role it was given, with
	// what the cart already has about it.
	const start = () => structuredClone($state.snapshot(withChanges(role, inCart)));
	let draft = $state<Role>(untrack(start));
	// The cart can also be changed outside the form. What is edited here stays.
	let before = untrack(start);
	let had = untrack(() => inCart);
	$effect(() => {
		const now = start();
		untrack(() => {
			if (sameRole(now, before)) return;
			const added = inCart.filter(
				({ kind, parent, until }) =>
					!had.some((each) => each.kind === kind && each.parent === parent && each.until === until)
			);
			draft = sameRole(draft, before) ? now : withChanges($state.snapshot(draft), added);
			before = now;
			had = inCart;
		});
	});
	let busy = $state(false);
	let error = $state('');
	let done = $state(''); // what went well
	$effect(() => {
		if (!done) return;
		const timer = setTimeout(() => (done = ''), DONE_SHOWN);
		return () => clearTimeout(timer);
	});
	let deleting = $state(false);
	// Created or deleted: the page is on its way to another role.
	let leaving = $state(false);

	const owner = $derived(isNew ? undefined : people.of(role.name));
	const tooLong = $derived(draft.name.length - LONGEST_NAME);
	const named = $derived(names.short(draft.name) !== '' && tooLong <= 0);
	const changed = $derived(isNew || !sameRole(draft, role));
	const edited = $derived(isNew || !sameRole(draft, withChanges(role, inCart)));
	const members = $derived(membersOf(roles, role.name));
	// The roles with the draft in place of what is saved.
	const preview = $derived([...roles.filter((each) => each.name !== draft.name), draft]);
	// The roles that give access are chosen under Access, and the others as parent roles. A
	// role that gives access itself has no access to choose, only what it is made of.
	const accessRoles = $derived(
		new Set([
			...schemaAccess(roles).flatMap(({ read, write }) => [read, write]),
			...catalogAccess(roles).map(({ create }) => create)
		])
	);
	const givesAccess = $derived(accessRoles.has(role.name));
	const isParent = (name: string) => givesAccess || !accessRoles.has(name);
	const parents = $derived(draft.member_of.filter(isParent).sort());
	// Not itself, what it already has, or what would make the membership circular.
	const addable = $derived(
		roles
			.map((each) => each.name)
			.filter(
				(name) =>
					name !== draft.name &&
					isParent(name) &&
					!draft.member_of.includes(name) &&
					!effectiveRoles(roles, name).has(draft.name)
			)
	);
	$effect(() => {
		router.unsaved = !leaving && !sameRole(draft, withChanges(role, inCart));
		if (router.unsaved) done = '';
	});
	$effect(() => () => {
		router.unsaved = false;
	});

	// Every membership ends, but for the one of a schema's write role in its read role.
	const mayLast = (parent: string) =>
		role.name.endsWith('_write') && parent === role.name.replace(/_write$/, '_read');
	// What is saved keeps its end date when it is chosen again, unless it has passed.
	const untilFor = (parent: string) => {
		const saved = untilOf(role, parent);
		const keeps = role.member_of.includes(parent) && !hasEnded(saved);
		return keeps ? saved : suggestedEnd(session.latestEnd);
	};
	// A request never makes a membership shorter, so there is nothing to ask for.
	const untilFixed = (parent: string) =>
		!me.admin && role.member_of.includes(parent) && untilOf(role, parent) === null;

	async function addToCart() {
		busy = true;
		error = '';
		try {
			const wanted = $state.snapshot(draft);
			if (isNew && roles.some((each) => each.name === wanted.name)) {
				throw new Error(`${names.show(wanted.name)} already exists`);
			}
			if (differsOtherwise(role, wanted, isNew)) {
				throw new Error(
					'a request can only ask for a new role, access and parent roles. The other fields have to be as they were.'
				);
			}
			const changes = changesTo(role, wanted, isNew);
			const endless = changes.find((change) => change.kind === 'join' && !change.until);
			if (endless?.parent) {
				throw new Error(`a request needs an end date for ${names.show(endless.parent)}`);
			}
			const cart = await putInCart(cluster, wanted.name, changes);
			leaving = isNew;
			router.unsaved = false;
			inbox.cart = cart;
			if (changes.length) inbox.added++;
			done = changes.length ? 'Added to cart' : 'Removed from cart';
			if (isNew) {
				inbox.cartOpen = true;
				location.hash = href('roles');
			} else draft = start();
		} catch (failure) {
			error = text(failure);
		}
		busy = false;
	}

	async function save() {
		busy = true;
		error = '';
		try {
			const before = await getRoles(cluster);
			const stored = before.find((each) => each.name === draft.name);
			if (isNew && stored) throw new Error(`${names.show(draft.name)} already exists`);
			if (!isNew && (!stored || !sameRole(stored, role))) {
				throw new Error(
					'someone else changed this role while you were editing it. Reload the page to see their version; your changes are not saved.'
				);
			}
			await saveRole(cluster, $state.snapshot(draft));
			if ((inbox.cart ?? []).some((change) => change.role === draft.name)) {
				inbox.cart = await putInCart(cluster, draft.name, []);
			}
			const after = await getRoles(cluster);
			leaving = isNew;
			router.unsaved = false;
			onchanged(after);
			done = 'Saved.';
			if (isNew) location.hash = href('roles', draft.name);
			else {
				const now = after.find((each) => each.name === draft.name);
				if (now) draft = structuredClone(now);
			}
		} catch (failure) {
			error = text(failure);
		}
		busy = false;
	}

	async function remove() {
		busy = true;
		error = '';
		try {
			await deleteRole(cluster, role.name);
			const [after] = await Promise.all([
				getRoles(cluster),
				people.refresh(),
				granters.refresh()
			]);
			leaving = true;
			router.unsaved = false;
			location.hash = href('roles');
			onchanged(after);
		} catch (failure) {
			error = text(failure);
			deleting = false;
		}
		busy = false;
	}

	function discard() {
		draft = start();
		error = '';
	}

	function limit(value: string) {
		draft.unlimited_connections = value === '';
		draft.connection_limit = value === '' ? null : Number(value);
	}

	// The field shows and takes local time; what is saved says its time zone.
	function localTime(iso: string | null): string {
		if (!iso) return '';
		const date = new Date(iso);
		return new Date(date.getTime() - date.getTimezoneOffset() * 60_000)
			.toISOString()
			.slice(0, 16);
	}
	function until(value: string) {
		draft.valid_until = value ? new Date(value).toISOString() : null;
	}
</script>

<!-- what the role is, and to the right of that its tree, when there is room -->
<div class="panes">
	<form
		class="card"
		onsubmit={(event) => {
			event.preventDefault();
			void (me.admin ? save() : addToCart());
		}}
	>
		{#if isNew}
			<div class="start">
				{@render where?.()}
				<label class="field">
					<span>Name</span>
					<!-- svelte-ignore a11y_autofocus -->
					<input
						class="mono"
						type="text"
						aria-label="Name"
						required
						autofocus
						value={names.short(draft.name)}
						oninput={(event) =>
							(draft.name =
								clusters.prefixOf(cluster) + names.short(event.currentTarget.value.trim()))}
					/>
					{#if tooLong > 0}
						<span class="late" role="alert"
							>{tooLong} {tooLong === 1 ? 'character' : 'characters'} too long: {draft.name} can be at most
							{LONGEST_NAME} in PostgreSQL.</span
						>
					{:else if names.short(draft.name)}
						<span class="mono other">{draft.name}</span>
					{/if}
				</label>
			</div>
		{:else}
			<div class="names">
				<h1 class="mono name" title={describe(roles, role.name)}>{names.show(role.name)}</h1>
				<p class="mono muted small other">{role.name}</p>
				{#if owner}<span class="badge" title="Whose role this is: {owner.id}">{owner.name}</span>{/if}
			</div>
		{/if}

		{#if inCart.length}
			<p class="notice">
				Shown with what your <a href={href('cart')}>cart</a> has for this role.
			</p>
		{/if}

		<fieldset disabled={busy}>
			<div class="checks">
				<label class="check">
					<input type="checkbox" bind:checked={draft.login} disabled={!me.admin && !isNew} />
					<span>Can log in</span>
				</label>
				<!-- A role does not get this from its parent roles, so it is for logging in with. -->
				{#if (draft.login && session.createCatalogs) || role.create_catalog || draft.create_catalog}
					<label class="check">
						<input
							type="checkbox"
							bind:checked={draft.create_catalog}
							disabled={!me.admin && !isNew}
						/>
						<span>Can create catalogs, and schemas in them</span>
					</label>
				{/if}
			</div>

			{#if !givesAccess}
				<section>
					<h2>Access</h2>
					<AccessFields {roles} bind:draft {untilFor} {untilFixed} />
				</section>
			{/if}

			<section>
				<h2>Parent roles</h2>
				{#if parents.length}
					<ul>
						{#each parents as parent (parent)}
							<li>
								<a class="mono" href={href('roles', parent)} title={describe(roles, parent)}
									>{names.show(parent)}</a
								>
								<span class="push">
									<UntilField
										until={untilOf(draft, parent)}
										of={names.show(parent)}
										fixed={untilFixed(parent)}
										optional={mayLast(parent)}
										onchange={(to) => (draft = join(draft, parent, to))}
									/>
								</span>
								<button
									type="button"
									class="remove"
									aria-label="Remove {names.show(parent)}"
									onclick={() => (draft = leave(draft, parent))}>✕</button
								>
							</li>
						{/each}
					</ul>
				{:else}
					<p class="muted small">No parent role.</p>
				{/if}
				<RolePicker
					options={addable}
					onpick={(name) => (draft = join(draft, name, untilFor(name)))}
				/>
			</section>

			<fieldset class="columns" disabled={!me.admin}>
				<label class="field">
					<span>Comment</span>
					<input
						type="text"
						value={draft.comment ?? ''}
						oninput={(event) => (draft.comment = event.currentTarget.value || null)}
					/>
				</label>
				<label class="field">
					<span>Connection limit</span>
					<input
						type="number"
						min="0"
						max="2147483647"
						step="1"
						placeholder="No limit"
						value={draft.connection_limit ?? ''}
						oninput={(event) => limit(event.currentTarget.value)}
					/>
				</label>
				{#if draft.login || draft.valid_until}
					<label class="field">
						<span>Password valid until</span>
						<input
							type="datetime-local"
							value={localTime(draft.valid_until)}
							onchange={(event) => until(event.currentTarget.value)}
						/>
					</label>
				{/if}
			</fieldset>
		</fieldset>

		{#if error}<p class="notice warn" role="alert">{error}</p>{/if}
		{#if done}<p class="notice ok" role="status">{done}</p>{/if}

		<div class="actions">
			{#if me.admin}
				<button class="primary" type="submit" disabled={busy || !changed || !named}>
					{isNew ? 'Create role' : 'Save'}
				</button>
			{/if}
			<button
				class:primary={!me.admin}
				type={me.admin ? 'button' : 'submit'}
				disabled={busy || !edited || !named}
				onclick={me.admin ? addToCart : undefined}
				>{inCart.length ? 'Update cart' : 'Add to cart'}</button
			>
			{#if isNew}
				<a class="button" href={href('roles')}>Cancel</a>
			{:else}
				<button type="button" disabled={busy || !edited} onclick={discard}>Discard changes</button>
				{#if me.admin}
					<button
						type="button"
						class="danger push"
						disabled={busy || deleting}
						onclick={() => (deleting = true)}>Delete role…</button
					>
				{/if}
			{/if}
		</div>

		{#if deleting}
			<div class="notice warn confirm" role="alertdialog" aria-label="Delete role">
				<p>
					Delete <strong class="mono">{names.show(role.name)}</strong> with its memberships and grants?
					{#if members.length}
						{members.length === 1 ? '1 role loses' : `${members.length} roles lose`} what they get through
						it: {members.map((name) => names.show(name)).join(', ')}.
					{/if}
				</p>
				<div class="actions">
					<button type="button" class="danger" disabled={busy} onclick={remove}>Delete role</button>
					<button type="button" disabled={busy} onclick={() => (deleting = false)}>Keep it</button>
				</div>
			</div>
		{/if}
	</form>

	<div class="side">
		{#if !isNew || draft.member_of.length}
			<section class="card tree" class:fills={keys.treeFills}>
				<div class="treetop">
					<h2>Access tree{changed ? ', with your changes' : ''}</h2>
					<button
						type="button"
						class="size"
						title="{keys.treeFills ? 'Minimize' : 'Maximize'} (m)"
						aria-label={keys.treeFills ? 'Minimize' : 'Maximize'}
						onclick={() => (keys.treeFills = !keys.treeFills)}
					>
						<!-- corners that point out, or in -->
						<svg viewBox="0 0 24 24" width="16" height="16" aria-hidden="true">
							<path
								d={keys.treeFills
									? 'M9 4v5H4M15 4v5h5M9 20v-5H4M15 20v-5h5'
									: 'M4 9V4h5M20 9V4h-5M4 15v5h5M20 15v5h-5'}
							/>
						</svg>
					</button>
				</div>
				<TreeText roles={preview} name={draft.name} saved={isNew ? null : role} />
				{#if inbox.cart?.length}
					<a class="button primary checkout" href={href('cart')}>Checkout ({inbox.cart.length}) →</a>
				{/if}
			</section>
		{/if}

		{#if !isNew}
			<section class="card members">
				<Members {cluster} {role} {roles} {me} {onchanged} />
			</section>
		{/if}
	</div>
</div>

<style>
	.panes {
		display: grid;
		grid-template-columns: minmax(0, 1fr);
		gap: 1rem;
	}
	.side {
		display: flex;
		flex-direction: column;
		gap: 1rem;
		min-width: 0;
	}
	@media (min-width: 1280px) {
		.panes {
			grid-template-columns: minmax(0, 3fr) minmax(0, 2fr);
		}
		/* A long tree scrolls, instead of making every pane longer. */
		.side {
			contain: size;
		}
		.side > section {
			overflow: auto;
			scrollbar-width: thin;
			scrollbar-color: var(--border-strong) transparent;
		}
		.tree {
			flex: 1;
			min-height: 0;
		}
		.members {
			flex: none;
			max-height: 55%;
		}
	}
	/* The tree scrolls and the button below it stays. */
	.tree {
		display: flex;
		flex-direction: column;
	}
	.checkout {
		flex: none;
		align-self: flex-end;
		margin-top: auto;
	}
	.treetop {
		display: flex;
		align-items: flex-start;
		justify-content: space-between;
		gap: 1rem;
	}
	.size {
		margin: -0.25rem -0.35rem 0 0;
		display: inline-flex;
		padding: 0.3rem;
	}
	.size svg {
		fill: none;
		stroke: currentColor;
		stroke-width: 2;
		stroke-linecap: round;
		stroke-linejoin: round;
	}
	.side > .tree.fills {
		position: fixed;
		inset: 0;
		z-index: 40;
		overflow: auto;
		border: 0;
		border-radius: 0;
	}
	form,
	form > fieldset {
		display: flex;
		flex-direction: column;
		gap: 1rem;
	}
	fieldset {
		border: 0;
		margin: 0;
		padding: 0;
		min-width: 0;
	}
	.name {
		font-size: 1.15rem;
		overflow-wrap: anywhere;
	}
	.field {
		display: flex;
		flex-direction: column;
		gap: 0.25rem;
	}
	.field > span {
		font-size: 0.8rem;
		color: var(--text-dim);
	}
	.field input {
		width: 100%;
	}
	.other,
	.late {
		overflow-wrap: anywhere;
	}
	.field > .late {
		color: var(--warn);
	}
	.names,
	.checks {
		display: flex;
		flex-wrap: wrap;
		align-items: baseline;
		gap: 0.2rem 1.5rem;
	}
	.names {
		column-gap: 0.75rem;
	}
	.start {
		display: flex;
		flex-wrap: wrap;
		gap: 0.75rem;
	}
	.start > .field {
		flex: 1 1 16rem;
		min-width: 0;
	}
	.check {
		display: flex;
		align-items: baseline;
		gap: 0.5rem;
	}
	.columns {
		display: grid;
		grid-template-columns: repeat(auto-fit, minmax(190px, 1fr));
		gap: 0.75rem;
	}
	ul {
		list-style: none;
		margin: 0;
		padding: 0;
	}
	section ul + :global(.picker) {
		margin-top: 0.5rem;
	}
	li {
		display: flex;
		align-items: center;
		gap: 0.5rem;
		padding: 0.15rem 0;
	}
	li a {
		overflow-wrap: anywhere;
	}
	p {
		margin: 0;
	}
	section p.small {
		margin-bottom: 0.4rem;
	}
	.remove {
		border: 0;
		background: transparent;
		color: var(--text-dim);
		padding: 0.1rem 0.45rem;
	}
	.remove:hover {
		color: var(--warn);
	}
	.actions {
		display: flex;
		flex-wrap: wrap;
		gap: 0.5rem;
	}
	.push {
		margin-left: auto;
	}
	.confirm {
		display: flex;
		flex-direction: column;
		gap: 0.75rem;
		overflow-wrap: anywhere;
	}
</style>
