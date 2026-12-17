<script lang="ts">
	import { decide, withdraw } from '../lib/api';
	import { approvedIn, inbox, isArchived, isUndecided, mayDecide, statusOf } from '../lib/inbox.svelte';
	import { names } from '../lib/names.svelte';
	import { go } from '../lib/router.svelte';
	import { text } from '../lib/session.svelte';
	import type { Change, RoleRequest, User } from '../lib/types';
	import ChangeText from './ChangeText.svelte';

	interface Props {
		request: RoleRequest;
		me: User;
		onchanged: () => Promise<void>;
	}
	let { request, me, onchanged }: Props = $props();

	const STATUS = {
		pending: 'waiting',
		approving: 'interrupted',
		approved: 'approved',
		rejected: 'rejected',
		withdrawn: 'withdrawn'
	} as const;
	const WHOLE = {
		waiting: 'waiting for review',
		approved: 'approved',
		partly: 'partly approved',
		rejected: 'rejected',
		withdrawn: 'withdrawn'
	} as const;

	let left = $state<number[]>([]); // the changes that are not chosen
	let note = $state('');
	let busy = $state(false);
	let error = $state('');

	const status = $derived(statusOf(request));
	const partlyDecided = $derived(
		status === 'waiting' && !request.changes.every(isUndecided)
	);
	const impossible = $derived(request.changes.filter((change) => change.impossible));
	const undecided = $derived(request.changes.filter(mayDecide));
	const chosen = $derived(undecided.filter((change) => !left.includes(change.id)));
	const stale = $derived(chosen.some((change) => change.impossible));
	const interrupted = $derived(undecided.some((change) => change.status === 'approving'));
	// Not while it may have been saved already.
	const canTakeBack = $derived(
		request.person_id === me.id &&
			request.changes.some(({ status }) => status === 'pending') &&
			!request.changes.some(({ status }) => status === 'approving')
	);
	const count = $derived(chosen.length === undecided.length ? '' : ` ${chosen.length}`);

	const time = (iso: string) =>
		new Date(iso).toLocaleString('sv-SE', { dateStyle: 'short', timeStyle: 'short' });
	const decision = (change: Change) =>
		change.decided_by && change.decided_at
			? `${change.decided_by}, ${time(change.decided_at)}${change.note ? `: ${change.note}` : ''}`
			: '';

	async function send(approve: boolean) {
		busy = true;
		error = '';
		try {
			await decide(request.id, {
				approve,
				change_ids: chosen.map((change) => change.id),
				note
			});
			note = '';
			left = [];
		} catch (failure) {
			error = names.showIn(text(failure));
		}
		await onchanged();
		busy = false;
	}
	async function takeBack(toCart: boolean) {
		if (!toCart && !confirm(`Withdraw "${request.title}"?`)) return;
		busy = true;
		error = '';
		let done = false;
		try {
			await withdraw(request.id, toCart);
			done = true;
		} catch (failure) {
			error = text(failure);
		}
		await onchanged();
		busy = false;
		if (done && toCart) {
			inbox.words = { title: request.title, motivation: request.motivation };
			go('cart');
		}
	}
</script>

<article class="card {status}" aria-label={request.title}>
	<header>
		<span class="title">
			<span class="muted">#{request.id}</span>
			<strong>{request.title}</strong>
			<span class="badge {status}">{WHOLE[status]}</span>
			{#if status === 'partly'}
				<span class="muted small">{approvedIn(request)} of {request.changes.length} approved</span>
			{:else if partlyDecided}
				<span class="muted small">partly decided</span>
			{/if}
			{#if isArchived(request)}<span class="badge">archived</span>{/if}
			{#if impossible.length}
				<span class="badge impossible"
					>{impossible.length === request.changes.length
						? 'must be altered'
						: `${impossible.length} must be altered`}</span
				>
			{/if}
		</span>
		<span class="muted small">{request.person_name}, {time(request.submitted_at)}</span>
	</header>
	<p class="motivation">{request.motivation}</p>
	<ul aria-label="Changes">
		{#each request.changes as change (change.id)}
			<li>
				<div class="change">
					{#if mayDecide(change)}
						<input
							type="checkbox"
							aria-label="Decide this change"
							checked={!left.includes(change.id)}
							disabled={busy}
							onchange={(event) =>
								(left = event.currentTarget.checked
									? left.filter((id) => id !== change.id)
									: [...left, change.id])}
						/>
					{/if}
					<ChangeText {change} />
					<span class="badge {change.status}">{STATUS[change.status]}</span>
				</div>
				{#if change.impossible}<p class="small late">Must be altered: {names.showIn(change.impossible, false)}</p>{/if}
				{#if decision(change)}<p class="muted small">{decision(change)}</p>{/if}
			</li>
		{/each}
	</ul>
	{#if error}<p class="notice warn" role="alert">{error}</p>{/if}
	{#if undecided.length}
		{#if interrupted}
			<p class="notice warn">
				An approval was interrupted, so it is not known whether the roles were saved. Approve the
				changes again: that does no harm if they were.
			</p>
		{/if}
		<div class="actions">
			<input type="text" aria-label="Note" placeholder="Note (optional)" maxlength="2000" bind:value={note} />
			<button
				class="primary"
				disabled={busy || !chosen.length || stale}
				title={stale ? 'A change that must be altered cannot be approved. Reject it, so that it can be requested again.' : undefined}
				onclick={() => send(true)}
				>Approve{count}</button
			>
			<button
				class="danger"
				disabled={busy || !chosen.length || chosen.some((change) => change.status === 'approving')}
				onclick={() => send(false)}>Reject{count}</button
			>
		</div>
	{/if}
	{#if canTakeBack}
		<div class="actions">
			<button disabled={busy} title="To alter it and submit it again" onclick={() => takeBack(true)}
				>Move back to cart</button
			>
			<button disabled={busy} onclick={() => takeBack(false)}>Withdraw</button>
		</div>
	{/if}
</article>

<style>
	article {
		display: flex;
		flex-direction: column;
		gap: 0.75rem;
		background: var(--bg);
	}
	article + :global(article) {
		margin-top: 1rem;
	}
	header {
		display: flex;
		flex-wrap: wrap;
		justify-content: space-between;
		gap: 0 1rem;
	}
	p {
		margin: 0;
	}
	.title {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		gap: 0.2rem 0.5rem;
	}
	article.approved,
	article.partly {
		border-left: 4px solid var(--ok);
	}
	article.rejected,
	article.waiting {
		border-left: 4px solid var(--warn);
	}
	article.waiting {
		border-left-color: var(--accent);
	}
	.late {
		color: var(--warn);
	}
	.motivation {
		white-space: pre-wrap;
		overflow-wrap: anywhere;
	}
	ul {
		list-style: none;
		margin: 0;
		padding: 0;
		border-top: 1px solid var(--border);
	}
	li {
		padding: 0.4rem 0;
		border-bottom: 1px solid var(--border);
	}
	.change {
		display: flex;
		align-items: center;
		gap: 0.6rem;
	}
	.change > .badge {
		margin-left: auto;
	}
	.badge.approved,
	.badge.partly {
		color: var(--ok);
		border-color: var(--ok);
	}
	.badge.rejected,
	.badge.impossible,
	.badge.approving {
		color: var(--warn);
		border-color: var(--warn);
	}
	.actions {
		display: flex;
		flex-wrap: wrap;
		gap: 0.5rem;
	}
	.actions input {
		flex: 1;
		min-width: 12rem;
	}
</style>
