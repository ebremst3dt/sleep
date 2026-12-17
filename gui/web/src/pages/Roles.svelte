<script lang="ts">
	import { untrack } from 'svelte';
	import PomeToCart from '../components/PomeToCart.svelte';
	import RoleForm from '../components/RoleForm.svelte';
	import { getRoles } from '../lib/api';
	import { clusters } from '../lib/clusters.svelte';
	import { describe, newRole } from '../lib/roles';
	import { granters } from '../lib/granters.svelte';
	import { inbox } from '../lib/inbox.svelte';
	import { keys } from '../lib/keys.svelte';
	import { names } from '../lib/names.svelte';
	import { people } from '../lib/people.svelte';
	import { go, href, router } from '../lib/router.svelte';
	import { text } from '../lib/session.svelte';
	import type { Role, User } from '../lib/types';

	let { me }: { me: User } = $props();

	// By the name of their cluster. null = not loaded yet.
	let found = $state.raw<ReadonlyMap<string, Role[]> | null>(null);
	const roles = $derived(found && [...found.values()].flat());
	let error = $state('');
	let search = $state('');
	let kind = $state<'all' | 'mine' | 'grants' | 'login' | 'nologin'>('all');

	$effect(() => {
		Promise.all(
			clusters.all.map(async ({ name }) => [name, await getRoles(name)] as const)
		).then(
			(each) => (found = new Map(each)),
			(failure) => (error = text(failure))
		);
	});

	// The cluster of the role that is open, or the one that a new role is made in.
	let newIn = $state('');
	const first = $derived(clusters.many ? '' : (clusters.all[0]?.name ?? ''));
	const open = $derived(
		router.view === 'new'
			? clusters.all.find(({ name }) => name === (newIn || clusters.only || first))
			: clusters.of(router.role)
	);
	$effect(() => {
		if (router.view !== 'new') newIn = '';
	});
	// A link can lead to a role in another cluster than the list is filtered to.
	$effect(() => {
		const to = open?.name;
		untrack(() => {
			if (to && clusters.only && to !== clusters.only) clusters.only = '';
		});
	});

	const mayLeave = () => !router.unsaved || confirm('Leave without saving your changes?');
	function filterTo(cluster: string) {
		const leaves = router.view === 'new' ? cluster !== open?.name : open && cluster !== open.name;
		if (cluster && leaves) {
			if (!mayLeave()) return;
			router.unsaved = false;
			newIn = '';
			if (router.view !== 'new') go('roles');
		}
		clusters.only = cluster;
	}
	function makeIn(cluster: string) {
		if (!mayLeave()) return;
		router.unsaved = false;
		newIn = cluster;
	}
	const save = (cluster: string, now: Role[]) => (found = new Map(found ?? []).set(cluster, now));

	// Such as when the arrow keys step past the end of what the list shows.
	function keepChosenInView(list: HTMLElement) {
		if (router.role) list.querySelector('.on')?.scrollIntoView({ block: 'nearest' });
	}

	const shown = $derived(
		(roles ?? []).filter(
			(role) =>
				(!clusters.only || clusters.of(role.name)?.name === clusters.only) &&
				names.show(role.name).includes(names.showIn(search.trim().toLowerCase())) &&
				(kind === 'all' ||
					(kind === 'mine'
						? people.of(role.name)?.id === me.id
						: kind === 'grants'
							? granters.mine.includes(role.name)
							: role.login === (kind === 'login')))
		)
	);
	$effect(() => {
		keys.listed = shown.map((role) => role.name);
		return () => (keys.listed = []);
	});
	$effect(() => () => (keys.treeFills = keys.advancedOpen = false));
	const selected = $derived(roles?.find((role) => role.name === router.role));
	// What a request starts with: the role that is open.
	const written = $derived(
		selected && open ? `--cluster ${open.name}\n--role ${names.short(selected.name)}\n  ` : ''
	);
	const applies = $derived(
		!open?.apply_changes
			? ''
			: open.pulse_minutes === null
				? 'What is saved reaches the cluster the next time someone starts a reconcile: its timer is off.'
				: `What is saved reaches the cluster at the next reconcile, every ${open.pulse_minutes} minutes.`
	);
</script>

{#snippet where()}
	<label class="in">
		<span>Cluster</span>
		<select
			value={open?.name ?? ''}
			onchange={({ currentTarget }) => {
				makeIn(currentTarget.value);
				currentTarget.value = open?.name ?? '';
			}}
		>
			<option value="" disabled>Choose where to create it…</option>
			{#each clusters.all as { name } (name)}
				<option value={name}>{name}</option>
			{/each}
		</select>
	</label>
{/snippet}

<div class="top">
	<div>
		<h1>Roles</h1>
		<p class="muted small">
			{#if !me.admin}An admin or a granter reviews what you ask for before it is saved.{/if}
			{applies}
		</p>
	</div>
	{#if inbox.cart}
		<button
			aria-expanded={keys.advancedOpen}
			title="Write a request in Pome notation"
			onclick={() => (keys.advancedOpen = !keys.advancedOpen)}
			>{keys.advancedOpen ? '▾' : '▸'} Advanced</button
		>
	{/if}
</div>

{#if error}
	<p class="notice warn" role="alert">{error}</p>
{:else if !roles || !inbox.cart}
	<p class="muted">Loading…</p>
{:else}
	{#if keys.advancedOpen}
		<section class="card advanced">
			<h2>Write a request in Pome notation</h2>
			<PomeToCart start={written} focused />
		</section>
	{/if}
	<div class="columns">
		<aside>
			<div class="filter">
				<input type="search" data-search placeholder="Search roles" aria-label="Search roles" bind:value={search} />
				<a class="button primary" href={href('new')}>New role</a>
			</div>
			<div class="filter">
				<select
					aria-label="Cluster"
					value={clusters.only}
					onchange={({ currentTarget }) => {
						filterTo(currentTarget.value);
						currentTarget.value = clusters.only;
						currentTarget.blur();
					}}
				>
					<option value="">All clusters</option>
					{#each clusters.all as { name } (name)}
						<option value={name}>{name}</option>
					{/each}
				</select>
				<select aria-label="Kind of role" bind:value={kind}>
					<option value="all">All roles</option>
					<option value="mine">My roles</option>
					{#if granters.mine.length}<option value="grants">Roles I grant</option>{/if}
					<option value="login">Can log in</option>
					<option value="nologin">Cannot log in</option>
				</select>
			</div>
			<nav class="card list" aria-label="Roles" {@attach keepChosenInView}>
				{#each shown as role (role.name)}
					<a
						href={href('roles', role.name)}
						class:on={role.name === router.role}
						aria-current={role.name === router.role ? 'page' : undefined}
					>
						<span class="mono" title={describe(roles, role.name)}
							>{names.show(role.name)}{#if role.login}<span class="login-star">*</span>{/if}</span
						>
					</a>
				{:else}
					<p class="muted small">{roles.length ? 'No role matches.' : 'No roles are declared yet.'}</p>
				{/each}
				<p class="muted small star"><span class="login-star">*</span> can log in to the cluster</p>
			</nav>
		</aside>
		<div class="detail">
			{#if router.view === 'new'}
				{#if open}
					{#key open.name}
						{@const cluster = open.name}
						<RoleForm
							{cluster}
							role={newRole(clusters.prefixOf(cluster))}
							isNew
							where={clusters.many ? where : undefined}
							roles={found?.get(cluster) ?? []}
							{me}
							onchanged={(now) => save(cluster, now)}
						/>
					{/key}
				{:else}
					<div class="card">{@render where()}</div>
				{/if}
			{:else if selected && open}
				{#key selected.name}
					{@const cluster = open.name}
					<RoleForm
						{cluster}
						role={selected}
						isNew={false}
						roles={found?.get(cluster) ?? []}
						{me}
						onchanged={(now) => save(cluster, now)}
					/>
				{/key}
			{:else if router.role}
				<p class="card muted">No role named {names.show(router.role)} is declared.</p>
			{:else}
				<p class="card muted">Choose a role to see what it is a member of.</p>
			{/if}
		</div>
	</div>
{/if}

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
	.advanced {
		margin-bottom: 1rem;
	}
	.advanced h2 {
		margin: 0 0 0.75rem;
	}
	.columns {
		display: grid;
		grid-template-columns: 310px minmax(0, 1fr);
		gap: 1rem;
		align-items: start;
	}
	aside,
	.detail {
		display: flex;
		flex-direction: column;
		gap: 0.6rem;
		min-width: 0;
	}
	.detail {
		gap: 1rem;
	}
	.filter {
		display: flex;
		gap: 0.5rem;
		height: 33px;
	}
	.filter select,
	.filter input {
		flex: 1;
		min-width: 0;
	}
	.in {
		display: flex;
		flex-direction: column;
		gap: 0.25rem;
	}
	.in span {
		font-size: 0.8rem;
		color: var(--text-dim);
	}
	.list {
		display: flex;
		flex-direction: column;
		padding: 0.35rem;
		scroll-padding-bottom: 2rem;
		/* 15 roles, and then it scrolls */
		max-height: calc(15 * 2rem + 0.7rem + 2px);
		overflow-y: auto;
		scrollbar-width: thin;
		scrollbar-color: var(--border-strong) transparent;
	}
	.list p {
		padding: 0.4rem;
	}
	.list .star {
		position: sticky;
		bottom: -0.35rem;
		margin-top: auto;
		padding: 0.4rem 0.5rem;
		background: var(--bg-elev);
	}
	.list a {
		flex-shrink: 0;
		display: flex;
		align-items: center;
		justify-content: space-between;
		gap: 0.5rem;
		min-height: 2rem;
		padding: 0.2rem 0.5rem;
		border-radius: 5px;
		color: var(--text);
	}
	.list a .mono {
		overflow-wrap: anywhere;
		font-size: 0.8rem;
	}
	.list a:hover {
		background: var(--bg-elev-2);
		text-decoration: none;
	}
	.list a.on {
		background: var(--bg-elev-2);
		box-shadow: inset 3px 0 0 var(--accent);
	}
	/* Side by side, the panes end at the same height: that of the form, or of 15 roles. */
	@media (min-width: 1280px) {
		.columns {
			align-items: stretch;
			min-height: var(--pane);
		}
		.list {
			flex: 1;
			contain: size;
			min-height: calc(15 * 2rem + 0.7rem + 2px);
			max-height: none;
		}
		.detail > :global(*) {
			flex: 1;
		}
	}
	@media (max-width: 760px) {
		.columns {
			grid-template-columns: 1fr;
		}
		.list {
			max-height: 35vh;
		}
	}
</style>
