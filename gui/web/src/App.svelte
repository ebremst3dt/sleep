<script lang="ts">
	import { untrack } from 'svelte';
	import BottomBar from './components/BottomBar.svelte';
	import PomeGuide from './components/PomeGuide.svelte';
	import { getPlatform } from './lib/api';
	import { clusters } from './lib/clusters.svelte';
	import { granters } from './lib/granters.svelte';
	import { inbox } from './lib/inbox.svelte';
	import { keys } from './lib/keys.svelte';
	import { people } from './lib/people.svelte';
	import { go, href, onRoles, router } from './lib/router.svelte';
	import { session, text } from './lib/session.svelte';
	import type { Platform } from './lib/types';
	import Admin from './pages/Admin.svelte';
	import Audit from './pages/Audit.svelte';
	import Cart from './pages/Cart.svelte';
	import People from './pages/People.svelte';
	import Requests from './pages/Requests.svelte';
	import Roles from './pages/Roles.svelte';

	let platform = $state.raw<Platform | null>(null);
	let error = $state('');

	// Again for another user.
	$effect(() => {
		if (!session.me?.id) return;
		error = '';
		const view = untrack(() => router.view);
		if (!session.me.admin && (view === 'people' || view === 'admin')) go('roles');
		untrack(load).catch((failure) => (error = text(failure)));
	});
	async function load() {
		const found = await getPlatform(); // first: it saves who is logged in
		clusters.learn(found);
		platform = found;
		await Promise.all([inbox.load(), people.load(), granters.load()]);
	}

	void session.start();
</script>

<svelte:head>
	<title>{platform ? `PomeGrant · ${platform.name}` : 'PomeGrant'}</title>
</svelte:head>

<svelte:window onkeydown={(event) => keys.handle(event)} />

{#snippet tab(label: string, to: string, open: boolean, count: number)}
	<a class="tab" class:active={open} href={to} aria-current={open ? 'page' : undefined}
		>{label}{#if count}<span class="count">{count}</span>{/if}</a
	>
{/snippet}

<div class="app">
	<header>
		<a class="brand" href={href('roles')}>
			<span>
				<span class="title">PomeGrant</span>
				<span class="subtitle"
					>Permissions{#if platform}<span class="platform" title="Platform">{platform.name}</span
						>{/if}</span
				>
			</span>
		</a>
		<nav aria-label="Main">
			{#if keys.hasTabs}
				{@render tab('Roles', href('roles', router.role), onRoles(), 0)}
				{@render tab(
					'Requests',
					href('requests'),
					router.view === 'requests',
					inbox.waiting
				)}
				{#if session.me?.admin}
					{@render tab('People', href('people'), router.view === 'people', 0)}
				{/if}
				{@render tab('Audit', href('audit'), router.view === 'audit', 0)}
				{#if session.me?.admin}
					{@render tab('Admin', href('admin'), router.view === 'admin', 0)}
				{/if}
			{/if}
		</nav>
		<div class="right">
			{#if clusters.all.length && session.me}
				{@const count = inbox.cart?.length ?? 0}
				<button
					class="cart"
					class:full={count > 0}
					aria-label="Cart, {count} {count === 1 ? 'change' : 'changes'}"
					aria-expanded={inbox.cartOpen}
					title="Your cart: check out to make a request"
					onclick={() => (inbox.cartOpen = !inbox.cartOpen && router.view !== 'cart')}
				>
					{#key inbox.added}
						<span class="symbol" class:pulse={inbox.added > 0}>
							<svg viewBox="0 0 24 24" width="20" height="20" aria-hidden="true">
								<path d="M3 4h2.5l2.2 10.5h10.2L20 7H7" />
								<circle cx="9.5" cy="19" r="1.4" />
								<circle cx="17" cy="19" r="1.4" />
							</svg>
							{#if count}<span class="cart-count">{count}</span>{/if}
						</span>
					{/key}
				</button>
				{#if inbox.cartOpen && router.view !== 'cart'}
					<aside class="card cartbox" aria-label="Cart">
						<button class="close" aria-label="Close the cart" onclick={() => (inbox.cartOpen = false)}
							>✕</button
						>
						<Cart />
					</aside>
				{/if}
			{/if}
			{#if session.me}
				<span class="small"
					>{session.me.name}{#if session.me.admin}<span
							class="star"
							role="img"
							aria-label="admin"
							title="Admin">★</span
						>{/if}</span
				>
				<button onclick={() => session.logout()}>Log out</button>
			{/if}
		</div>
	</header>

	<main>
		{#if session.expired && session.me}
			<p class="notice warn" role="alert">
				Your login has run out, so nothing can be saved. Copy what you want to keep, then
				<button onclick={() => session.login()}>log in again</button>
			</p>
		{/if}
		{#if !session.loaded}
			<p class="muted">Loading…</p>
		{:else if !session.me}
			<div class="card login">
				<h1>PomeGrant</h1>
				<p class="muted">Decide which roles exist and what they are members of.</p>
				{#if session.error}<p class="notice warn" role="alert">{session.error}</p>{/if}
				{#if session.wasIdle}
					<p class="notice">
						You were logged out after {session.idleMinutes} min without activity.
					</p>
				{/if}
				{#if session.canLogIn}
					<button class="primary" onclick={() => session.login()}>Log in</button>
				{/if}
			</div>
		{:else if error}
			<p class="notice warn" role="alert">{error}</p>
		{:else if !platform}
			<p class="muted">Loading…</p>
		{:else if clusters.all.length}
			{#key session.me.id}
				{#if router.view === 'requests'}
					<Requests me={session.me} />
				{:else if router.view === 'people' && session.me.admin}
					<People />
				{:else if router.view === 'admin' && session.me.admin}
					<Admin platform={platform.name} />
				{:else if router.view === 'audit'}
					<Audit platform={platform.name} manyClusters={clusters.many} />
				{:else if router.view === 'cart'}
					<Cart checkout />
				{:else}
					<Roles me={session.me} />
				{/if}
			{/key}
		{:else}
			<p class="card muted">No cluster is stored for platform {platform.name} yet.</p>
		{/if}
	</main>
</div>

<BottomBar />
{#if keys.guideOpen}<PomeGuide onclose={() => (keys.guideOpen = false)} />{/if}

<style>
	.app {
		max-width: 1440px;
		margin: 0 auto;
		padding: 0 1.25rem 5rem;
	}
	header {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		gap: 0.5rem 1.25rem;
		padding: 0.9rem 0;
		margin-bottom: 1.5rem;
		border-bottom: 1px solid var(--border);
	}
	.brand {
		display: flex;
		align-items: center;
		gap: 0.6rem;
	}
	.brand:hover {
		text-decoration: none;
	}
	.title,
	.subtitle {
		display: block;
		font-weight: 700;
		line-height: 1.2;
	}
	.title {
		font-size: 1.15rem;
	}
	.subtitle {
		font-size: 0.72rem;
		color: var(--text-dim);
		text-transform: uppercase;
		letter-spacing: 0.05em;
	}
	.platform {
		margin-left: 0.4rem;
		padding-left: 0.4rem;
		border-left: 1px solid var(--border-strong);
		color: var(--accent);
		text-transform: none;
		letter-spacing: 0;
	}
	.tab {
		padding: 0.4rem 0.55rem;
		border-bottom: 3px solid transparent;
		color: var(--text);
		font-weight: 500;
	}
	.tab:hover {
		text-decoration: none;
	}
	.tab.active {
		border-bottom-color: var(--accent);
	}
	.count {
		margin-left: 0.35rem;
		padding: 0.05rem 0.4rem;
		border-radius: 999px;
		background: var(--primary);
		color: #fff;
		font-size: 0.7rem;
	}
	.right {
		margin-left: auto;
		display: flex;
		align-items: center;
		gap: 0.6rem;
	}
	.cart,
	.close {
		border: 0;
		background: transparent;
		color: var(--text-dim);
	}
	.cart {
		position: relative;
		display: inline-flex;
		padding: 0.3rem 0.45rem;
	}
	.symbol {
		display: inline-flex;
	}
	@media (prefers-reduced-motion: no-preference) {
		.pulse {
			animation: pulse 0.35s ease-in-out 2;
		}
	}
	@keyframes pulse {
		50% {
			transform: scale(1.3);
		}
	}
	.cart:hover,
	.cart.full {
		color: var(--accent);
	}
	.cart svg {
		fill: none;
		stroke: currentColor;
		stroke-width: 1.8;
		stroke-linecap: round;
		stroke-linejoin: round;
	}
	.cart-count {
		position: absolute;
		top: -0.2rem;
		right: -0.3rem;
		min-width: 1.05rem;
		padding: 0 0.25rem;
		border-radius: 999px;
		background: var(--accent);
		color: var(--bg-elev);
		font-size: 0.68rem;
		font-weight: 700;
		line-height: 1.05rem;
		text-align: center;
	}
	.cartbox {
		position: fixed;
		top: 68px;
		right: max(16px, calc((100vw - 1440px) / 2 + 1.25rem));
		z-index: 30;
		width: min(560px, calc(100vw - 32px));
		max-height: 70vh;
		overflow-y: auto;
		box-shadow: 0 6px 20px rgba(0, 0, 0, 0.4);
	}
	.close {
		position: absolute;
		top: 0.5rem;
		right: 0.6rem;
		padding: 0.1rem 0.45rem;
	}
	.star {
		margin-left: 0.25rem;
		color: var(--accent);
	}
	main > .notice {
		margin: 0 0 1rem;
	}
	.login {
		max-width: 360px;
		margin: 15vh auto 0;
		display: flex;
		flex-direction: column;
		gap: 0.8rem;
		text-align: center;
	}
	.login p {
		margin: 0;
	}
</style>
