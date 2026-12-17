<script lang="ts">
	import RequestCard from '../components/RequestCard.svelte';
	import { ARCHIVE_DAYS, inbox, isArchived, statusOf } from '../lib/inbox.svelte';
	import { text } from '../lib/session.svelte';
	import type { RoleRequest, User } from '../lib/types';

	let { me }: { me: User } = $props();

	type Filter = 'all' | 'waiting' | 'approved' | 'rejected' | 'archived';
	const FILTERS: [Filter, string][] = [
		['all', 'All'],
		['waiting', 'Waiting'],
		['approved', 'Approved'],
		['rejected', 'Rejected'],
		['archived', 'Archived']
	];

	let filter = $state<Filter>('waiting');
	let onlyMine = $state(false);
	let error = $state('');

	const whose = $derived(
		(inbox.requests ?? []).filter((request) => !onlyMine || request.person_id === me.id)
	);
	function isIn(request: RoleRequest, which: Filter): boolean {
		if (which === 'all') return true;
		if (which === 'archived' || isArchived(request)) return which === 'archived' && isArchived(request);
		const status = statusOf(request);
		return which === (status === 'partly' ? 'approved' : status);
	}
	const shown = $derived(whose.filter((request) => isIn(request, filter)));

	async function refresh() {
		try {
			await inbox.refresh();
			error = '';
		} catch (failure) {
			error = text(failure);
		}
	}
	$effect(() => void refresh());
</script>

<svelte:window onfocus={refresh} />

<div class="top">
	<h1>Requests</h1>
	<div class="filters">
		<div class="switch" role="group" aria-label="Status">
			{#each FILTERS as [which, label] (which)}
				<button class:on={filter === which} aria-pressed={filter === which} onclick={() => (filter = which)}
					>{label}
					<span class="count">{whose.filter((request) => isIn(request, which)).length}</span></button
				>
			{/each}
		</div>
		{#if me.admin || inbox.requests?.some(({ person_id }) => person_id !== me.id)}
			<div class="switch" role="group" aria-label="Whose requests">
				<button class:on={!onlyMine} aria-pressed={!onlyMine} onclick={() => (onlyMine = false)}>All</button>
				<button class:on={onlyMine} aria-pressed={onlyMine} onclick={() => (onlyMine = true)}>Mine</button>
			</div>
		{/if}
	</div>
</div>

{#if filter === 'archived'}
	<p class="muted small archive">A request comes here {ARCHIVE_DAYS} days after its last decision.</p>
{/if}
{#if error}<p class="notice warn" role="alert">{error}</p>{/if}

<div class="card pane">
	{#if inbox.requests}
		{#each shown as request (request.id)}
			<RequestCard {request} {me} onchanged={refresh} />
		{:else}
			<p class="muted">
				{inbox.requests.length ? 'No requests here.' : 'There are no requests yet.'}
			</p>
		{/each}
	{:else if !error}
		<p class="muted">Loading…</p>
	{/if}
</div>

<style>
	p {
		margin: 0;
	}
	.top {
		display: flex;
		flex-wrap: wrap;
		align-items: flex-start;
		justify-content: space-between;
		gap: 1rem;
		min-height: 33px;
		margin-bottom: 1rem;
	}
	.filters {
		display: flex;
		flex-wrap: wrap;
		gap: 0.5rem;
	}
	.count {
		opacity: 0.7;
		font-size: 0.85em;
	}
	.archive {
		margin-bottom: 1rem;
	}
	.notice {
		margin-bottom: 1rem;
	}
</style>
