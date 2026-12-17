<script lang="ts">
	import ChangeText from '../components/ChangeText.svelte';
	import PomeToCart from '../components/PomeToCart.svelte';
	import { removeFromCart, submitCart } from '../lib/api';
	import { inbox } from '../lib/inbox.svelte';
	import { names } from '../lib/names.svelte';
	import { href } from '../lib/router.svelte';
	import { text } from '../lib/session.svelte';
	import type { Change } from '../lib/types';

	// The box under the cart symbol shows what is in it. Checking out is a page, where it
	// gets a title and a reason and is submitted.
	let { checkout = false }: { checkout?: boolean } = $props();

	let title = $state(inbox.words.title);
	let motivation = $state(inbox.words.motivation);
	let busy = $state(false);
	let error = $state('');

	const impossible = $derived((inbox.cart ?? []).some((change) => change.impossible));

	async function act(action: () => Promise<void>) {
		busy = true;
		error = '';
		try {
			await action();
		} catch (failure) {
			error = names.showIn(text(failure));
		}
		busy = false;
	}
	const remove = (change: Change) =>
		act(async () => {
			inbox.cart = await removeFromCart(change.id);
		});
	const submit = () =>
		act(async () => {
			try {
				await submitCart(title, motivation);
			} catch (failure) {
				await inbox.refresh(); // it shows which change must be altered
				throw failure;
			}
			inbox.cart = [];
			inbox.words = { title: '', motivation: '' };
			location.hash = href('requests');
			await inbox.refresh();
		});
</script>

{#snippet changes(cart: Change[])}
	<ul class:card={checkout} aria-label="In the cart">
		{#each cart as change (change.id)}
			<li>
				<div>
					<ChangeText {change} />
					{#if change.impossible}
						<p class="small late">Must be altered: {names.showIn(change.impossible, false)}</p>
					{/if}
				</div>
				<button
					type="button"
					class="remove"
					disabled={busy}
					title="Take this out"
					aria-label="Take this out"
					onclick={() => remove(change)}>✕</button
				>
			</li>
		{/each}
	</ul>
{/snippet}

{#if checkout}
	<h1>Checkout</h1>
	<p class="muted small">
		Once you submit this, it cannot be changed, and an admin reviews it.
	</p>
{:else}
	<h2>Your cart</h2>
{/if}

{#if error}<p class="notice warn" role="alert">{error}</p>{/if}

{#if !inbox.cart}
	<p class="muted">Loading…</p>
{:else if !inbox.cart.length}
	<p class:card={checkout} class="muted">
		Your cart is empty. Change a role under <a href={href('roles')}>Roles</a>, and add it
		to the cart{#if checkout}, or write it below{:else}, or
			<a href={href('cart')} onclick={() => (inbox.cartOpen = false)}>write it</a> in Pome notation{/if}.
	</p>
{:else}
	{#if !checkout}
		{@render changes(inbox.cart)}
		<a
			class="button primary"
			href={href('cart')}
			onclick={() => (inbox.cartOpen = false)}>Checkout ({inbox.cart.length}) →</a
		>
	{:else}
		<form
			onsubmit={(event) => {
				event.preventDefault();
				void submit();
			}}
		>
			<div class="card about">
				<label>
					<span>Title</span>
					<input type="text" required maxlength="200" bind:value={title} />
				</label>
				<label>
					<span>Why</span>
					<textarea required rows="4" maxlength="4000" bind:value={motivation}></textarea>
				</label>
			</div>
			{@render changes(inbox.cart)}
			<div>
				<button class="primary" disabled={busy || impossible || !title.trim() || !motivation.trim()}
					>Submit request</button
				>
			</div>
		</form>
	{/if}
{/if}
{#if checkout && inbox.cart}
	<section class="card write">
		<h2>Add by Pome notation</h2>
		<PomeToCart />
	</section>
{/if}

<style>
	.write {
		margin-top: 1rem;
	}
	.write h2 {
		margin: 0 0 0.75rem;
	}
	p {
		margin: 0 0 1rem;
	}
	.late {
		margin: 0;
		color: var(--warn);
	}
	ul {
		list-style: none;
		margin: 0 0 1rem;
	}
	ul:not(.card) {
		padding: 0;
	}
	.remove {
		border: 0;
		background: transparent;
		color: var(--text-dim);
		padding: 0.1rem 0.45rem;
	}
	.remove:hover:not(:disabled) {
		color: var(--warn);
	}
	li {
		display: flex;
		align-items: center;
		justify-content: space-between;
		gap: 1rem;
		padding: 0.4rem 0;
	}
	li + li {
		border-top: 1px solid var(--border);
	}
	.about,
	label {
		display: flex;
		flex-direction: column;
		gap: 0.25rem;
	}
	.about {
		gap: 1rem;
		margin-bottom: 1rem;
	}
	label span {
		font-size: 0.8rem;
		color: var(--text-dim);
	}
</style>
