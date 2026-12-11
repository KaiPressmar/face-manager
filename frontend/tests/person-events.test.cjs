const test = require('node:test');
const assert = require('node:assert/strict');
const load = require('./load-typescript.cjs');
const { changesPersonList, changesPersonReview } = load('src/utils/personEvents.ts');

test('background progress never reloads the person list', () => {
  assert.equal(changesPersonList('background_progress'), false);
  assert.equal(changesPersonList('library_identity'), false);
  assert.equal(changesPersonList('image_rename'), false);
});

test('events that can create, rename, merge or delete persons reload it', () => {
  for (const reason of ['rename_person', 'person_names', 'delete_person', 'assign_person', 'undo_face_action',
    'redo_face_action', 'database_import', 'faces_batch:assign_person', 'accept_person_suggestions', 'new_reason', undefined]) {
    assert.equal(changesPersonList(reason), true, String(reason));
  }
});

test('review previews ignore progress ticks but follow assignment changes', () => {
  assert.equal(changesPersonReview('background_progress'), false);
  assert.equal(changesPersonReview('rename_cluster'), false);
  for (const reason of ['assign_person', 'dismiss_person_suggestion', 'undo_face_action', 'autocluster', 'delete_person', undefined]) {
    assert.equal(changesPersonReview(reason), true, String(reason));
  }
});
