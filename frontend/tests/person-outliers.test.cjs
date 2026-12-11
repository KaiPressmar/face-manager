const test = require('node:test');
const assert = require('node:assert/strict');
const load = require('./load-typescript.cjs');
const {
  actionTargets, assignmentOrigin, countFlagged, flaggedSummary, focusAfterRemoval, groupBySuggestion, isFlagged,
  keyBelongsToControl, moveFocus, outlierBadge, outlierFeedback, outlierKeyAction, protectedWarning, pruneSelection,
  selectableIds, toggleSelection,
} = load('src/utils/personOutliers.ts');

const face = (id, extra = {}) => ({
  face_id: id, image_id: id * 10, cluster_id: 1, score: 1 - id / 100, reason: 'Weit vom typischen Aussehen', reason_code: 'atypical',
  suggested_person_id: null, suggested_person_name: null, related_person_id: null, provenance: 'automatic',
  is_manual: false, is_confirmed: false, ...extra,
});
const items = [
  face(1, { reason_code: 'other_person', suggested_person_id: 5, suggested_person_name: 'Anna' }),
  face(2, { reason_code: 'closer_to_other', suggested_person_id: 5, suggested_person_name: 'Anna', is_manual: true, provenance: 'manual' }),
  face(3, { suggested_person_id: 6, suggested_person_name: 'Ben', is_confirmed: true, provenance: 'accepted' }),
  face(4),
];

test('faces another person is close to count as flagged', () => {
  assert.deepEqual(items.map(isFlagged), [true, true, false, false]);
  assert.equal(countFlagged(items), 2);
  assert.equal(flaggedSummary(0, 4), 'Kein Gesicht fällt durch große Ähnlichkeit mit einer anderen Person auf.');
  assert.equal(flaggedSummary(1, 4), '1 Gesicht ähnelt eher einer anderen Person.');
  assert.equal(flaggedSummary(2, 4), '2 Gesichter ähneln eher einer anderen Person.');
  assert.equal(flaggedSummary(0, 0), '');
});

test('manual and confirmed faces are badged and never part of "select all"', () => {
  assert.equal(outlierBadge(items[0]), undefined);
  assert.equal(outlierBadge(items[1]), 'Manuell');
  assert.equal(outlierBadge(items[2]), 'Bestätigt');
  assert.equal(outlierBadge({ is_manual: true, is_confirmed: true }), 'Bestätigt');
  assert.deepEqual(selectableIds(items), [1, 4]);
});

test('the stored assignment origin is derived from the provenance', () => {
  assert.equal(assignmentOrigin({ provenance: 'accepted' }), 'confirmed');
  assert.equal(assignmentOrigin({ provenance: 'manual' }), 'manual');
  assert.equal(assignmentOrigin({ provenance: 'automatic' }), 'automatic');
  assert.equal(assignmentOrigin({ provenance: null }), 'unknown');
});

test('selection toggles without mutating and forgets faces that left the list', () => {
  const none = new Set();
  const one = toggleSelection(none, 1);
  assert.deepEqual([...one], [1]);
  assert.equal(none.size, 0);
  assert.equal(toggleSelection(one, 1, true), one);
  assert.deepEqual([...toggleSelection(one, 1)], []);
  const pruned = pruneSelection(new Set([1, 2, 9]), items);
  assert.deepEqual([...pruned], [1, 2]);
  const same = new Set([1]);
  assert.equal(pruneSelection(same, items), same);
});

test('actions use the selection, or the focused face when nothing is selected', () => {
  assert.deepEqual(actionTargets(items, new Set([4, 1]), 2).map((item) => item.face_id), [1, 4]);
  assert.deepEqual(actionTargets(items, new Set(), 2).map((item) => item.face_id), [2]);
  assert.deepEqual(actionTargets(items, new Set(), 99), []);
});

test('faces with a suggestion are grouped by the suggested person', () => {
  const groups = groupBySuggestion(items);
  assert.deepEqual(groups.map((group) => [group.personId, group.personName, group.faces.map((item) => item.face_id)]),
    [[5, 'Anna', [1, 2]], [6, 'Ben', [3]]]);
});

test('J and K move the focus and stop at the ends', () => {
  assert.equal(moveFocus(items, undefined, 1), 1);
  assert.equal(moveFocus(items, undefined, -1), 4);
  assert.equal(moveFocus(items, 2, 1), 3);
  assert.equal(moveFocus(items, 4, 1), 4);
  assert.equal(moveFocus(items, 1, -1), 1);
  assert.equal(moveFocus([], 1, 1), undefined);
});

test('after a move the focus goes to the next remaining face, then the previous one', () => {
  assert.equal(focusAfterRemoval(items, new Set([2]), 2), 3);
  assert.equal(focusAfterRemoval(items, new Set([4]), 4), 3);
  assert.equal(focusAfterRemoval(items, new Set([3, 4]), 3), 2);
  assert.equal(focusAfterRemoval(items, new Set([1]), 3), 3);
  assert.equal(focusAfterRemoval(items, new Set([1, 2, 3, 4]), 1), undefined);
});

test('keys map to actions and leave browser shortcuts alone', () => {
  assert.deepEqual(outlierKeyAction({ key: 'j' }), { type: 'focus', delta: 1 });
  assert.deepEqual(outlierKeyAction({ key: 'K' }), { type: 'focus', delta: -1 });
  assert.deepEqual(outlierKeyAction({ key: ' ' }), { type: 'toggle' });
  assert.deepEqual(outlierKeyAction({ key: 'm' }), { type: 'move' });
  assert.deepEqual(outlierKeyAction({ key: 'R' }), { type: 'remove' });
  assert.deepEqual(outlierKeyAction({ key: 'Enter' }), { type: 'open' });
  assert.deepEqual(outlierKeyAction({ key: 'Escape' }), { type: 'clear' });
  assert.equal(outlierKeyAction({ key: 'r', ctrlKey: true }), undefined);
  assert.equal(outlierKeyAction({ key: 'm', metaKey: true }), undefined);
  assert.equal(outlierKeyAction({ key: 'x' }), undefined);
});

test('space and enter keep their meaning on controls; text fields keep every key', () => {
  assert.equal(keyBelongsToControl({ type: 'toggle' }, true, false), true);
  assert.equal(keyBelongsToControl({ type: 'open' }, true, false), true);
  assert.equal(keyBelongsToControl({ type: 'remove' }, true, false), false);
  assert.equal(keyBelongsToControl({ type: 'toggle' }, false, false), false);
  assert.equal(keyBelongsToControl({ type: 'remove' }, false, true), true);
});

test('feedback and the warning for decided faces read as German sentences', () => {
  assert.equal(outlierFeedback('move', 1, 'Anna'), '1 Gesicht zu „Anna“ verschoben.');
  assert.equal(outlierFeedback('assign', 3, 'Anna'), '3 Gesichter zu „Anna“ verschoben.');
  assert.equal(outlierFeedback('remove', 2), '2 Gesichter aus der Person entfernt. Sie liegen jetzt unter „Ohne Namen“.');
  assert.equal(outlierFeedback('not_face', 1), '1 Gesicht als „Kein Gesicht“ aussortiert.');
  assert.equal(protectedWarning([items[0], items[3]]), undefined);
  assert.equal(protectedWarning([items[1]]), 'Dieses Gesicht hast du selbst zugeordnet oder bestätigt.');
  assert.equal(protectedWarning([items[1], items[2], items[0]]), '2 dieser Gesichter hast du selbst zugeordnet oder bestätigt.');
});
