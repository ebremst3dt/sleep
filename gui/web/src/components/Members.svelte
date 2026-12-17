<script lang="ts">
	import { getRoles, putGranters, putMember, removeMember } from '../lib/api';
	import { granters } from '../lib/granters.svelte';
	import { names } from '../lib/names.svelte';
	import { people } from '../lib/people.svelte';
	import { describe, effectiveRoles, suggestedEnd, untilOf } from '../lib/roles';
	import { href } from '../lib/router.svelte';
	import { session, text } from '../lib/session.svelte';
	import type { Role, User } from '../lib/types';
	import RolePicker from './RolePicker.svelte';
	import UntilField from './UntilField.svelte';

	interface Props {
		cluster: string;
		role: Role;
		roles: Role[]; // of that cluster
		me: User;
		onchanged: (roles: Role[]) => void;
	}
	let { cluster, role, roles, me, onchanged }: Props = $props();

	let busy = $state(false);
	let error = $state('');

	const members = $derived(roles.filter((each) => each.member_of.includes(role.name)));
	const deciders = $derived(granters.of(role.name));
	const decides = $derived(granters.by(role.name));
	const grants = $derived(me.admin || granters.mine.includes(role.name));
	// Themselves, also through a role they are a member of. The server has the same rule.
	const theirs = $derived(
		new Set(
			me.admin
				? []
				: (people.all?.find(({ id }) => id === me.id)?.roles ?? []).flatMap((own) => [
						...effectiveRoles(roles, own.role)
					])
		)
	);
	const mayChange = (member: Role) => grants && (me.admin || member.login);
	const addable = $derived(
		roles
			.filter(
				(each) =>
					each.login &&
					each.name !== role.name &&
					!theirs.has(each.name) &&
					!each.member_of.includes(role.name) &&
					!effectiveRoles(roles, role.name).has(each.name)
			)
			.map((each) => each.name)
	);
	const canGrant = $derived(
		roles
			.filter((each) => each.login && !deciders.some(({ granter }) => granter === each.name))
			.map((each) => each.name)
	);

	async function act(action: () => Promise<void>) {
		busy = true;
		error = '';
		try {
			await action();
		} catch (failure) {
			error = names.showIn(text(failure));
		}
		try {
			await granters.refresh();
			onchanged(await getRoles(cluster));
		} catch (failure) {
			error = text(failure);
		}
		busy = false;
	}
	const add = (member: string, until: string | null) =>
		act(async () => {
			if (!until) throw new Error('A member needs a last day.');
			await putMember(cluster, role.name, member, until);
		});
	// null: no longer a granter.
	const setGranter = (granter: string, to: { until: string | null } | null) =>
		act(async () => {
			const others = deciders.filter((each) => each.granter !== granter);
			if (to && !to.until) throw new Error('A granter needs a last day.');
			const changed = to?.until ? [{ granter, until: to.until }] : [];
			await putGranters(cluster, role.name, [...others, ...changed]);
		});
</script>

{#snippet link(name: string)}
	<a class="mono" href={href('roles', name)} title={describe(roles, name)}>{names.show(name)}</a>
{/snippet}

<fieldset disabled={busy}>
	<h2>Members</h2>
	{#if members.length}
		<ul>
			{#each members as member (member.name)}
				<li>
					{@render link(member.name)}
					{#if mayChange(member)}
						<span class="push">
							<!-- made again when it is refused, so that it shows what is saved -->
							{#key busy}
								<UntilField
									until={untilOf(member, role.name)}
									of={names.show(member.name)}
									fixed={theirs.has(member.name)}
									onchange={(until) => add(member.name, until)}
								/>
							{/key}
						</span>
						<button
							type="button"
							class="remove"
							aria-label="Remove {names.show(member.name)} from {names.show(role.name)}"
							onclick={() => act(() => removeMember(cluster, role.name, member.name))}>✕</button
						>
					{/if}
				</li>
			{/each}
		</ul>
	{:else}
		<p class="muted small">No role is a member of this one.</p>
	{/if}
	{#if grants}
		<RolePicker
			inline
			label="Add a member"
			options={addable}
			onpick={(member) => add(member, suggestedEnd(session.latestEnd))}
		/>
	{/if}

	{#if deciders.length || me.admin}
		<h2 title="They add and remove members without an admin">Granters</h2>
		{#if deciders.length}
			<ul>
				{#each deciders as { granter, until } (granter)}
					<li>
						{@render link(granter)}
						{#if me.admin && people.all && !people.of(granter)}
							<span class="small late" title="Say whose it is under People">nobody's role yet</span>
						{/if}
						{#if me.admin}
							<span class="push">
								<UntilField
									{until}
									of={names.show(granter)}
									onchange={(to) => setGranter(granter, { until: to })}
								/>
							</span>
							<button
								type="button"
								class="remove"
								aria-label="{names.show(granter)} is no longer a granter"
								onclick={() => setGranter(granter, null)}>✕</button
							>
						{/if}
					</li>
				{/each}
			</ul>
		{:else}
			<p class="muted small">Only admins decide the members.</p>
		{/if}
		{#if me.admin}
			<RolePicker
				inline
				label="Add a granter"
				options={canGrant}
				onpick={(granter) => setGranter(granter, { until: suggestedEnd(session.latestEnd) })}
			/>
		{/if}
	{/if}

	{#if decides.length}
		<h2>Granter of</h2>
		<ul>
			{#each decides as each (each.role)}<li>{@render link(each.role)}</li>{/each}
		</ul>
	{/if}
	{#if error}<p class="notice warn" role="alert">{error}</p>{/if}
</fieldset>

<style>
	fieldset {
		border: 0;
		margin: 0;
		padding: 0;
		min-width: 0;
	}
	h2:not(:first-child) {
		margin-top: 1rem;
	}
	ul {
		list-style: none;
		margin: 0 0 0.4rem;
		padding: 0;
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
		margin: 0 0 0.4rem;
	}
	.push {
		margin-left: auto;
	}
	.late {
		color: var(--warn);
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
	.notice {
		margin: 0.5rem 0 0;
	}
</style>
