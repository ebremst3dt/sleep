import { names } from './names.svelte';
import type { Role, Wanted } from './types';

// The defaults of shared.postgres.role.Role.
export const newRole = (name: string): Role => ({
	name,
	superuser: false,
	inherit: true,
	create_role: false,
	create_catalog: false,
	login: false,
	replication: false,
	bypass_rls: false,
	unlimited_connections: true,
	connection_limit: null,
	valid_until: null,
	config: {},
	member_of: [],
	member_until: {},
	comment: null
});

// Memberships are a set: the store returns them by name, whatever order they were
// sent in.
export const sameRole = (a: Role, b: Role) => fingerprint(a) === fingerprint(b);
const fingerprint = (role: Role) =>
	JSON.stringify(
		Object.entries({
			...role,
			member_of: [...role.member_of].sort().map((parent) => [parent, time(untilOf(role, parent))]),
			member_until: null
		}).sort(([a], [b]) => (a < b ? -1 : 1))
	);
const time = (iso: string | null) => (iso === null ? null : Date.parse(iso));

// When the membership ends. null = it does not.
export const untilOf = (role: Role, parent: string) => role.member_until[parent] ?? null;
export const hasEnded = (until: string | null) =>
	until !== null && Date.parse(until) <= Date.now();

export function join(role: Role, parent: string, until: string | null): Role {
	const { member_of, member_until } = leave(role, parent);
	return {
		...role,
		// By name, like the store returns them, so that nothing moves when a date changes.
		member_of: [...member_of, parent].sort(),
		member_until: until === null ? member_until : { ...member_until, [parent]: until }
	};
}
export function leave(role: Role, parent: string): Role {
	const { [parent]: _, ...member_until } = role.member_until;
	return { ...role, member_of: role.member_of.filter((name) => name !== parent), member_until };
}

// What has to be asked for to make saved into draft, as far as a request can.
export function changesTo(saved: Role, draft: Role, isNew: boolean): Wanted[] {
	const change = { role: draft.name, parent: null, until: null, login: null, create_catalog: null };
	const joins = draft.member_of.filter(
		(parent) =>
			!saved.member_of.includes(parent) ||
			time(untilOf(saved, parent)) !== time(untilOf(draft, parent))
	);
	return [
		...(isNew
			? [
					{
						...change,
						kind: 'create' as const,
						login: draft.login,
						create_catalog: draft.create_catalog
					}
				]
			: []),
		...saved.member_of
			.filter((parent) => !draft.member_of.includes(parent))
			.map((parent) => ({ ...change, kind: 'leave' as const, parent })),
		...joins.map((parent) => ({
			...change,
			kind: 'join' as const,
			parent,
			until: untilOf(draft, parent)
		}))
	];
}
export function withChanges(role: Role, changes: Wanted[]): Role {
	return changes.reduce((now, { kind, parent, until }) => {
		if (parent === null) return now;
		return kind === 'leave' ? leave(now, parent) : join(now, parent, until);
	}, role);
}
// Whether the draft differs in something that a request cannot ask for.
export const differsOtherwise = (saved: Role, draft: Role, isNew: boolean) =>
	!sameRole(
		{ ...saved, member_of: [], member_until: {} },
		{
			...draft,
			login: isNew ? saved.login : draft.login,
			create_catalog: isNew ? saved.create_catalog : draft.create_catalog,
			name: saved.name,
			member_of: [],
			member_until: {}
		}
	);

// The roles without the memberships that have ended, which give nothing any more.
export const withoutEnded = (roles: Role[]): Role[] =>
	roles.map((role) => ({
		...role,
		member_of: role.member_of.filter((parent) => !hasEnded(untilOf(role, parent)))
	}));

// A day that is chosen is included: the membership ends when it is over, where the
// browser is.
export function endOfDay(day: string): string {
	const date = new Date(`${day}T00:00`);
	date.setDate(date.getDate() + 1);
	return date.toISOString();
}
export function lastDay(until: string): string {
	return dayOf(new Date(Date.parse(until) - 1));
}
function dayOf(date: Date): string {
	const two = (part: number) => String(part).padStart(2, '0');
	return `${date.getFullYear()}-${two(date.getMonth() + 1)}-${two(date.getDate())}`;
}
// The last day whose end is not after latestEnd, also in another time zone than the server.
export function latestDay(latestEnd: string): string {
	const date = new Date(latestEnd);
	date.setDate(date.getDate() - 1);
	return dayOf(date);
}
// What is suggested: one year, or less if access cannot last that long.
export function suggestedEnd(latestEnd: string): string {
	const date = new Date();
	date.setFullYear(date.getFullYear() + 1);
	const [oneYear, latest] = [dayOf(date), latestDay(latestEnd)];
	return endOfDay(oneYear < latest ? oneYear : latest);
}

export const membersOf = (roles: Role[], name: string) =>
	roles.filter((role) => role.member_of.includes(name)).map((role) => role.name);

// The role itself and every role it is a member of, also through other roles.
export function effectiveRoles(roles: Role[], name: string): Set<string> {
	const byName = new Map(roles.map((role) => [role.name, role]));
	const found = new Set<string>();
	const pending = [name];
	for (let current = pending.pop(); current !== undefined; current = pending.pop()) {
		if (found.has(current)) continue;
		found.add(current);
		pending.push(...(byName.get(current)?.member_of ?? []));
	}
	return found;
}

export interface Reached {
	role: string;
	through: string[]; // from the role that logs in, to the one that is a member of it
	until: string | null; // when the first membership on the way ends. null = none does.
}

// Every role that it gets access from, also through other roles. Where there are several
// ways to one, the way that lasts the longest.
export function reachedFrom(roles: Role[], login: string): Reached[] {
	const byName = new Map(withoutEnded(roles).map((role) => [role.name, role]));
	const found = new Map<string, Reached>();
	const time = (until: string | null) => (until === null ? Infinity : Date.parse(until));
	const pending: Reached[] = [{ role: login, through: [], until: null }];
	for (let at = pending.pop(); at !== undefined; at = pending.pop()) {
		const role = byName.get(at.role);
		for (const parent of role?.member_of ?? []) {
			const ends = untilOf(role!, parent);
			const until = time(ends) < time(at.until) ? ends : at.until;
			const before = found.get(parent);
			if (parent === login || (before && time(before.until) >= time(until))) continue;
			const reached = { role: parent, through: [...at.through, at.role], until };
			found.set(parent, reached);
			pending.push(reached);
		}
	}
	return [...found.values()].sort((a, b) => (a.role < b.role ? -1 : 1));
}

export type Level = 'none' | 'read' | 'write';

export interface SchemaAccess {
	label: string; // such as warehouse_finance
	read: string; // the role that reads it
	write: string; // the role that writes it
}
export interface CatalogAccess {
	label: string; // such as warehouse
	create: string; // the role that may create schemas in it
}

// The roles that shared/schema_roles.py makes for access, found by their names because the
// API does not return the declared schemas.
export function schemaAccess(roles: Role[]): SchemaAccess[] {
	const byName = new Map(roles.map((role) => [role.name, role]));
	return roles.flatMap(({ name: read, login }) => {
		if (login || !read.endsWith('_read')) return [];
		const base = read.slice(0, -'_read'.length);
		const write = `${base}_write`;
		if (!byName.get(write)?.member_of.includes(read)) return [];
		return [{ label: names.short(base), read, write }];
	});
}
export function catalogAccess(roles: Role[]): CatalogAccess[] {
	return roles
		.filter((role) => !role.login && role.name.endsWith('_create'))
		.map(({ name }) => ({ label: names.short(name.slice(0, -'_create'.length)), create: name }));
}

// What each role is, after its cluster name, to show when the mouse is over its name.
const described = new WeakMap<Role[], Map<string, string>>();
export function describe(roles: Role[], name: string): string {
	let found = described.get(roles);
	if (!found) {
		found = new Map(
			roles.map((role) => [
				role.name,
				`Role that ${role.login ? 'can' : 'cannot'} log in to the cluster${role.create_catalog ? ', and can create catalogs' : ''}`
			])
		);
		for (const { label, read, write } of schemaAccess(roles)) {
			found.set(read, `Role that reads schema ${label}`);
			found.set(write, `Role that reads and writes schema ${label}`);
		}
		for (const { label, create } of catalogAccess(roles)) {
			found.set(create, `Role that may create schemas in catalog ${label}`);
		}
		described.set(roles, found);
	}
	return `${name}\n${found.get(name) ?? 'Role'}`;
}

// changed: it is new, or its end date is another.
export type TreeChange = 'changed' | 'removed';

export interface TreeLine {
	branch: string; // the lines in front of the name
	name: string;
	login: boolean;
	until: string | null; // when the membership in the line above it ends
	change: TreeChange | null; // what is different from what is saved
}

// The role and, nested under it, every role it is a member of: the same tree as
// access_tree in visualization/access.py, without the roles it may only grant,
// which the API does not return.
// saved: the role as it is saved, to point out what is different. null = it is not
// saved yet, undefined = nothing is pointed out.
export function accessTree(roles: Role[], name: string, saved?: Role | null): TreeLine[] {
	const byName = new Map(roles.map((role) => [role.name, role]));
	const lines: TreeLine[] = [];

	function changeOf(role: Role, parent: string): TreeChange | null {
		if (!saved || role.name !== saved.name) return null;
		if (!saved.member_of.includes(parent)) return 'changed';
		if (!role.member_of.includes(parent)) return 'removed';
		return time(untilOf(saved, parent)) === time(untilOf(role, parent)) ? null : 'changed';
	}
	// path: a membership that is circular can be typed in the form before it is saved
	function add(line: TreeLine, indent: string, path: string[]) {
		lines.push(line);
		const role = byName.get(line.name);
		if (!role || path.includes(line.name) || line.change === 'removed') return;
		const parents =
			saved?.name === role.name
				? [...new Set([...role.member_of, ...saved.member_of])].sort()
				: role.member_of;
		parents.forEach((parent, index) => {
			const last = index === parents.length - 1;
			add(
				{
					branch: indent + (last ? '└── ' : '├── '),
					name: parent,
					login: byName.get(parent)?.login ?? false,
					until: untilOf(role, parent),
					change: changeOf(role, parent)
				},
				indent + (last ? '    ' : '│   '),
				[...path, role.name]
			);
		});
	}
	const login = byName.get(name)?.login ?? false;
	add({ branch: '', name, login, until: null, change: saved === null ? 'changed' : null }, '', []);
	return lines;
}
