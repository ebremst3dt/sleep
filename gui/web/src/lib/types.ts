// schema.ts is generated from the Python classes by `npm run types`. Run it again
// when one of them changes.
import type { components } from './schema';

type Schemas = components['schemas'];

// Never with the password hash: the backend leaves it out.
export type Role = Required<Omit<Schemas['Role'], 'hashed_password'>>;
export type Cluster = Schemas['ClusterSettings'];
export type Platform = Schemas['ShownPlatform'];
export type User = Schemas['User'];
// Of a change, only what is asked for is sent: the server sets the rest.
export type Change = Required<Schemas['Change']>;
export type Wanted = Pick<Change, 'kind' | 'role' | 'parent' | 'until' | 'login' | 'create_catalog'>;
export type AddedToCart = Omit<Schemas['AddedToCart'], 'cart'> & { cart: Change[] };
export type CartChanges = Omit<Schemas['CartChanges'], 'changes'> & { changes: Change[] };
export type NotationProblem = Schemas['NotationProblem'];
export type RoleRequest = Omit<Schemas['RoleRequest'], 'changes'> & { changes: Change[] };
export type Person = Schemas['Person'];
export type OwnRole = Schemas['OwnRole'];
export type Granter = Required<Schemas['Granter']>;
export type ShownGranters = Omit<Schemas['ShownGranters'], 'granters'> & { granters: Granter[] };
export type Snapshots = Schemas['Snapshots'];
export type Snapshot = Schemas['Snapshot'];
export type Difference = Schemas['Difference'];
// What to import or restore: a snapshot that the app keeps, or a text in Pome notation.
export type Chosen = { restore: boolean } & ({ snapshot: number } | { text: string });
export type AuditAction = Schemas['AuditAction'];
export type AuditEntry = Schemas['AuditEntry'];
export type AuditPage = Schemas['AuditPage'];
export type AuditFilter = {
	action: AuditAction | null;
	since: string | null;
	before: string | null;
	text: string;
};
export type Decision = Schemas['Decision'];
export type GuiConfig = Schemas['GuiConfig'];
