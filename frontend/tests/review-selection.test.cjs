const test = require('node:test');
const assert = require('node:assert/strict');
const load = require('./load-typescript.cjs');
const { majorityGroup, remapByRepresentative, sampleFaces } = load('src/utils/selectionRemap.ts');
const selection = load('src/components/clusters/personBatchSelection.ts');
const { arrangeOpenGroups, matchesGroupSize } = load('src/components/clusters/openGroupFilters.ts');

const group = (cluster_id, face_ids) => ({ cluster_id, face_ids });

test('a regrouped open group is found through its portrait face', () => {
  const groups = [{ cluster_id: 40, representative_face_id: 7 }, { cluster_id: 41, representative_face_id: 99 }];
  assert.equal(remapByRepresentative([5, 6, 7], groups), 40);
  assert.equal(remapByRepresentative([1, 2], groups), null);
  const ambiguous = [...groups, { cluster_id: 42, representative_face_id: 5 }];
  assert.equal(remapByRepresentative([5, 7], ambiguous), null, 'Two candidates are not guessed');
});

test('the group holding most of the looked-up faces wins', () => {
  const lookups = new Map([[1, 40], [2, 41], [3, 41], [4, null], [5, 99]]);
  assert.equal(majorityGroup(lookups, new Set([40, 41])), 41);
  assert.equal(majorityGroup(new Map([[1, 40], [2, 41]]), new Set([40, 41])), 40, 'Ties keep the first group');
  assert.equal(majorityGroup(new Map([[1, 99]]), new Set([40])), null, 'Groups outside the list do not count');
  assert.equal(majorityGroup(new Map(), new Set([40])), null);
});

test('lookups spread over the known faces', () => {
  assert.deepEqual(sampleFaces([3, 1], [1, 2], 6), [3, 1, 2]);
  const sample = sampleFaces([], Array.from({ length: 100 }, (_, index) => index + 1), 4);
  assert.deepEqual(sample, [1, 26, 51, 76]);
});

test('faces and groups toggle in and out of the batch selection', () => {
  const groups = [group(1, [10, 11]), group(2, [20]), group(null, [30])];
  let excluded = new Set();
  assert.deepEqual(selection.selectedBatchFaces(groups, excluded), [10, 11, 20, 30], 'Everything starts selected');
  excluded = selection.toggleFaceExclusion(excluded, 11);
  assert.deepEqual(selection.selectedBatchFaces(groups, excluded), [10, 20, 30]);
  excluded = selection.toggleGroupExclusion(excluded, groups[0]);
  assert.equal(selection.isGroupExcluded(excluded, groups[0]), true, 'X excludes the whole group');
  assert.deepEqual(selection.selectedBatchFaces(groups, excluded), [20, 30]);
  excluded = selection.toggleGroupExclusion(excluded, groups[0]);
  assert.deepEqual(selection.selectedBatchFaces(groups, excluded), [10, 11, 20, 30], 'X again includes it');
  excluded = selection.toggleFaceExclusion(excluded, 20);
  assert.deepEqual(selection.excludedBatchFaces(groups, excluded), [20]);
  assert.deepEqual(selection.selectedBatchFaces(groups, new Set(), new Set([30])), [10, 11, 20],
    'A face without a preview is not accepted unseen');
  assert.equal(selection.batchGroupKey(groups[2]), 'faces-30');
});

test('exclusions survive a reload where their faces are still proposed', () => {
  const excluded = new Set([10, 20, 99]);
  const reloaded = [group(1, [10, 11]), group(5, [20])];
  assert.equal(selection.keepExclusions(excluded, reloaded, false), excluded, 'Faces on later pages keep their choice');
  assert.deepEqual([...selection.keepExclusions(excluded, reloaded, true)], [10, 20]);
});

test('further pages append without repeating groups or faces', () => {
  const first = [group(1, [10, 11]), group(2, [20])];
  const merged = selection.appendGroups(first, [group(2, [20]), group(3, [11, 30]), group(4, [40])]);
  assert.deepEqual(merged.map((item) => [item.cluster_id, item.face_ids]), [[1, [10, 11]], [2, [20]], [3, [30]], [4, [40]]]);
  assert.deepEqual(selection.withoutFaces(merged, [20, 30]).map((item) => item.cluster_id), [1, 4]);
});

test('a photo conflict blocks only while all its faces stay selected', () => {
  const conflicts = [[10, 20], [30]];
  assert.deepEqual([...selection.blockingConflictFaces(conflicts, new Set([10, 20, 30]))].sort(), [10, 20, 30]);
  assert.deepEqual([...selection.blockingConflictFaces(conflicts, new Set([10, 30]))], [30]);
  assert.equal(selection.blockingConflictFaces(undefined, new Set([10])).size, 0);
});

test('J/K move between groups, arrows between faces', () => {
  const counts = [3, 0, 2];
  const move = (focus, step) => selection.moveBatchFocus(counts, focus, step);
  assert.deepEqual(move({ group: 0, face: 2 }, 'next-group'), { group: 2, face: 0 }, 'Empty groups are skipped');
  assert.deepEqual(move({ group: 2, face: 1 }, 'next-group'), { group: 2, face: 1 }, 'The last group stays');
  assert.deepEqual(move({ group: 2, face: 1 }, 'previous-group'), { group: 0, face: 0 });
  assert.deepEqual(move({ group: 0, face: 2 }, 'next-face'), { group: 2, face: 0 });
  assert.deepEqual(move({ group: 2, face: 0 }, 'previous-face'), { group: 0, face: 2 });
  assert.deepEqual(move({ group: 9, face: 9 }, 'first'), { group: 0, face: 0 });
  assert.deepEqual(move({ group: 0, face: 0 }, 'last'), { group: 2, face: 1 });
  assert.deepEqual(selection.moveBatchFocus([], { group: 3, face: 1 }, 'next-face'), { group: 0, face: 0 });
});

test('„Ohne Namen“ filters and sorts groups by size', () => {
  const groups = [{ id: 'a', face_count: 3 }, { id: 'b', face_count: 1 }, { id: 'c', face_count: 12 }, { id: 'd', face_count: 3 }];
  assert.deepEqual(arrangeOpenGroups(groups, 'largest', 'all').map((item) => item.id), ['c', 'a', 'd', 'b']);
  assert.deepEqual(arrangeOpenGroups(groups, 'smallest', 'all').map((item) => item.id), ['b', 'a', 'd', 'c']);
  assert.deepEqual(arrangeOpenGroups(groups, 'default', '2-3').map((item) => item.id), ['a', 'd']);
  assert.deepEqual(arrangeOpenGroups(groups, 'largest', '11+').map((item) => item.id), ['c']);
  assert.equal(matchesGroupSize(1, '1'), true);
  assert.equal(matchesGroupSize(4, '4-10'), true);
  assert.equal(matchesGroupSize(10, '11+'), false);
});

test('accepting all splits large selections into whole-group calls', () => {
  const groups = [group(1, [1, 2, 3]), group(2, [4, 5]), group(3, [6, 7, 8, 9]), group(4, [10])];
  assert.deepEqual(selection.planAcceptChunks(groups, new Set(), new Set(), 5000), [[1, 2, 3, 4, 5, 6, 7, 8, 9, 10]]);
  // Groups stay together while they fit; excluded and preview-less faces are left out.
  assert.deepEqual(selection.planAcceptChunks(groups, new Set([2]), new Set([10]), 5),
    [[1, 3, 4, 5], [6, 7, 8, 9]]);
  // A group larger than one call is split; no call exceeds the limit and no face repeats.
  const big = [group(1, [1, 2]), group(2, [3, 4, 5, 6, 7]), group(3, [3, 8])];
  const chunks = selection.planAcceptChunks(big, new Set(), new Set(), 3);
  assert.ok(chunks.every((chunk) => chunk.length > 0 && chunk.length <= 3));
  assert.deepEqual(chunks.flat().sort((a, b) => a - b), [1, 2, 3, 4, 5, 6, 7, 8]);
  assert.deepEqual(selection.planAcceptChunks(groups, new Set([1, 2, 3, 4, 5, 6, 7, 8, 9, 10])), []);
  assert.equal(selection.MAX_BATCH_ACCEPT_FACES, 5000);
});

test('the total to accept counts faces in groups not seen yet', () => {
  const loaded = [group(1, [1, 2, 3]), group(2, [4])];
  assert.equal(selection.selectedTotal(120, loaded, new Set()), 120);
  assert.equal(selection.selectedTotal(120, loaded, new Set([1, 4])), 118);
  assert.equal(selection.selectedTotal(120, loaded, new Set([1]), new Set([1, 2])), 118, 'An excluded face without preview counts once');
  assert.equal(selection.selectedTotal(2, loaded, new Set([1, 2, 3])), 0);
});

test('an accepted person stays hidden while only left-out faces are listed', () => {
  const entry = (token, face_ids, face_count = face_ids.length) => ({
    token, face_count, group_offset: 0, group_count: 1, groups: [group(5, face_ids)],
  });
  const settled = { token: 't1', faces: new Set([1, 2, 3, 4]) };
  assert.equal(selection.isSettledEntry(entry('t1', [3, 4]), settled), true);
  assert.equal(selection.isSettledEntry(entry('t1', [3, 9]), settled), false, 'A face the reviewer never saw shows the person again');
  assert.equal(selection.isSettledEntry(entry('t1', [3], 7), settled), false, 'More faces than were reviewed');
  assert.equal(selection.isSettledEntry(entry('t2', [3]), settled), false, 'A new suggestion pass shows the person again');
  assert.equal(selection.isSettledEntry(entry('t1', [3]), undefined), false);
});

const groupOf = (cluster_id, count, start) => group(cluster_id, Array.from({ length: count }, (_, index) => start + index));

test('unseen faces are those of groups never on screen and those behind „weitere anzeigen“', () => {
  const groups = [groupOf(1, 30, 100), groupOf(2, 3, 200), groupOf(3, 2, 300)];
  const seen = new Set(['group-1']);
  // Group 1 was seen but shows only 24 of its 30 faces; groups 2 and 3 were never on screen.
  assert.equal(selection.countUnseenFaces(groups, seen, new Set(), new Set()), 6 + 3 + 2);
  // Opening „weitere anzeigen“ shows the rest of group 1; an expanded group counts as seen.
  assert.equal(selection.countUnseenFaces(groups, seen, new Set(['group-1', 'group-2']), new Set()), 2);
  assert.equal(selection.countUnseenFaces(groups, new Set(), new Set(['group-1']), new Set()), 5);
  // Excluded faces and faces without a preview are not part of the selection and never count.
  assert.equal(selection.countUnseenFaces(groups, seen, new Set(), new Set([129, 200]), new Set([201])), 5 + 1 + 2);
  assert.equal(selection.countUnseenFaces([], seen, new Set(), new Set()), 0);
  // The page size of a group is a parameter, so the rule follows the display.
  assert.equal(selection.countUnseenFaces(groups, seen, new Set(), new Set(), new Set(), 10), 20 + 3 + 2);
  assert.equal(selection.FACES_PER_GROUP, 24);
});

test('only faces in seen or expanded groups count as viewed', () => {
  const groups = [groupOf(1, 30, 100), groupOf(2, 3, 200), group(null, [900])];
  const viewed = selection.viewedBatchFaces(groups, new Set(['group-1', 'faces-900']), new Set(['group-2']));
  assert.equal(viewed.size, 24 + 3 + 1);
  assert.equal(viewed.has(123), true);
  assert.equal(viewed.has(124), false, 'A face behind „weitere anzeigen“ was not viewed');
  assert.equal(viewed.has(201), true);
  const restricted = selection.restrictToFaces(groups, viewed);
  assert.deepEqual(restricted.map((item) => item.face_ids.length), [24, 3, 1]);
  assert.equal(restricted[1], groups[1], 'An untouched group is kept as it is');
  // Accepting only the viewed faces plans no call for faces nobody looked at.
  assert.deepEqual(selection.planAcceptChunks(restricted, new Set([100])).flat().length, 27);
});

test('a partial accept keeps the person in place with fewer faces and groups', () => {
  const person = (person_id, groups, extra = {}) => ({
    person_id, groups, face_count: groups.reduce((sum, item) => sum + item.face_ids.length, 0),
    group_count: groups.length, nextGroupOffset: groups.length, ...extra,
  });
  const list = [person(1, [group(1, [1, 2])]), person(2, [group(5, [10, 11]), group(6, [12]), group(7, [13])], { group_count: 9, face_count: 20 }),
    person(3, [group(9, [30])])];
  const next = selection.applyPartialAccept(list, 2, [10, 12]);
  assert.deepEqual(next.map((item) => item.person_id), [1, 2, 3], 'The queue keeps its order');
  assert.equal(next[0], list[0]);
  assert.equal(next[2], list[2]);
  assert.deepEqual(next[1].groups.map((item) => item.face_ids), [[11], [13]]);
  assert.equal(next[1].face_count, 18, 'The server count shrinks by what was accepted');
  assert.equal(next[1].group_count, 8, 'A group that vanished no longer counts');
  assert.equal(next[1].nextGroupOffset, 2, 'The paging offset follows the vanished group');
  assert.deepEqual(list[1].groups.map((item) => item.face_ids), [[10, 11], [12], [13]], 'The input is not changed');
  assert.deepEqual(selection.applyPartialAccept(list, 99, [1]), list);
});

test('faces that stay open decide whether an accept is partial', () => {
  const person = { face_count: 10, groups: [group(1, [1, 2, 3]), group(2, [4])] };
  assert.equal(selection.openFacesAfterAccept(person, [1, 2, 3, 4], new Set()), 6, 'Six faces are not loaded yet');
  assert.equal(selection.openFacesAfterAccept({ ...person, face_count: 4 }, [1, 2, 3], new Set([4])), 0, 'A face left out is settled');
  assert.equal(selection.openFacesAfterAccept({ ...person, face_count: 4 }, [1, 2], new Set(), new Set([3])), 1, 'Only face 4 stays open');
  assert.equal(selection.openFacesAfterAccept({ ...person, face_count: 4 }, [1, 2], new Set([3]), new Set([3])), 1, 'Left out twice counts once');
});

test('the displayed order of persons survives a reload while pinned', () => {
  const persons = [{ person_id: 4 }, { person_id: 2 }, { person_id: 1 }, { person_id: 3 }];
  assert.deepEqual(selection.orderByPinned(persons, [1, 2, 3]).map((item) => item.person_id), [1, 2, 3, 4]);
  assert.deepEqual(selection.orderByPinned(persons, [9, 3]).map((item) => item.person_id), [3, 4, 2, 1], 'A person gone from the list is ignored');
  assert.deepEqual(selection.orderByPinned(persons, null).map((item) => item.person_id), [4, 2, 1, 3]);
  assert.deepEqual(selection.orderByPinned(persons, []).map((item) => item.person_id), [4, 2, 1, 3]);
});
