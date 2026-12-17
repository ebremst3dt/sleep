<script lang="ts">
	import Dialog from './Dialog.svelte';
	import PomeText from './PomeText.svelte';

	let { onclose }: { onclose: () => void } = $props();

	// With the long flags, which are the easiest to understand.
	const EXAMPLE = `--cluster local

--role analyst
  --read warehouse_marts:2027-06-30

--role human_alice --id SE2321000016-AB12
  --parent analyst:2027-06-30
  --read-write warehouse_raw:2027-06-30
  --granter analyst:2027-06-30

--role serviceacc_loader --connection-limit 20 --comment "loads raw every night"
  --create warehouse:2027-06-30
`;
	const ROLE = [
		['--cluster local', 'The roles after it are in this cluster.'],
		['--role analyst', 'A role. human_ starts a person’s role, and serviceacc_ a program’s. Only those can log in.'],
		['--id SE2321000016-AB12', 'Whose role it is. They do not have to have logged in yet.'],
		['-L 5\n--connection-limit 5', 'At most 5 connections at once.'],
		['--password-exp 2027-01-31', 'The last day its password works.'],
		['--comment "text"', 'A comment.']
	];
	const GETS = [
		['-p analyst\n--parent analyst', 'Parent role: it gets everything that analyst has.'],
		['-r warehouse_raw\n--read warehouse_raw', 'Read the schema raw in the catalog warehouse.'],
		['-rw warehouse_raw\n--read-write warehouse_raw', 'Read and write in it.'],
		['-c warehouse\n--create warehouse', 'Create schemas in the catalog warehouse.'],
		['-c *\n--create *', 'Create catalogs.'],
		['-g analyst\n--granter analyst', 'Granter: whoever the role belongs to adds people to analyst, and removes them.'],
		['-r warehouse_raw:2027-06-30', 'After the : is its last day. The same for -p, -rw, -c and -g.'],
		['-r warehouse_raw:remove', 'Take it away. Only in a request, and for -p, -r, -rw and -c.']
	];
</script>

{#snippet flags(rows: string[][])}
	<table>
		<tbody>
			{#each rows as [written, meaning] (written)}
				<tr><td class="mono">{written}</td><td>{meaning}</td></tr>
			{/each}
		</tbody>
	</table>
{/snippet}

<Dialog title="Pome notation" {onclose}>
	<p>Roles and what they may do, as text. Anyone can write a request in it: open Advanced under
		Roles, or use the box at the checkout.
		Admins export and import it under Admin.</p>
	<PomeText text={EXAMPLE} />
	<h2>A role</h2>
	{@render flags(ROLE)}
	<h2>What it gets</h2>
	{@render flags(GETS)}
	<h2>Good to know</h2>
	<ul>
		<li>Spaces and new lines mean nothing, so a small role fits on one line.</li>
		<li>What follows a # is a comment.</li>
		<li>The short and the long form of a flag mean the same, and one text can have both.</li>
		<li>Every -p, -r, -rw, -c and -g must have a last day, except -c *.</li>
		<li>
			In a request, what is not written stays. To take it away, write :remove after it. --id, -L, --password-exp, --comment and -g
			cannot be asked for.
		</li>
		<li>A role that is imported becomes exactly what the text says. What is not written, it loses, so there is no :remove there.</li>
		<li>Passwords are never in it.</li>
	</ul>
</Dialog>

<style>
	p,
	h2 {
		margin: 0;
	}
	h2 {
		margin-top: 0.5rem;
	}
	table {
		border-collapse: collapse;
		font-size: 0.88rem;
	}
	td {
		padding: 0.35rem 1rem 0.35rem 0;
		border-bottom: 1px solid var(--border);
		vertical-align: top;
	}
	td:first-child {
		width: 16rem;
		white-space: pre-line; /* the short form, and the long one under it */
		color: var(--accent);
	}
	ul {
		margin: 0;
		padding-left: 1.2rem;
		font-size: 0.88rem;
	}
</style>
