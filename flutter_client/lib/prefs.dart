// Client-side hunt memory: which listings the user has SAVED (starred) or DISMISSED (hidden).
// The treasure hunt needs memory — "first to the deal wins" means he must never re-scan a car he
// already triaged. Persisted in the browser's localStorage (web build), keyed by Listing.identity
// ("source:city:post_id"), so the state survives reloads without any backend/account.
import 'dart:html' as html;

class Prefs {
  static const _kSaved = 'vr_saved';
  static const _kDismissed = 'vr_dismissed';

  final Set<String> saved = _load(_kSaved);
  final Set<String> dismissed = _load(_kDismissed);

  static Set<String> _load(String key) {
    final raw = html.window.localStorage[key];
    if (raw == null || raw.isEmpty) return <String>{};
    return raw.split('\n').where((e) => e.isNotEmpty).toSet();
  }

  static void _store(String key, Set<String> s) =>
      html.window.localStorage[key] = s.join('\n');

  bool isSaved(String id) => saved.contains(id);
  bool isDismissed(String id) => dismissed.contains(id);

  void toggleSaved(String id) {
    saved.contains(id) ? saved.remove(id) : saved.add(id);
    _store(_kSaved, saved);
  }

  void dismiss(String id) {
    dismissed.add(id);
    _store(_kDismissed, dismissed);
  }

  void undismiss(String id) {
    dismissed.remove(id);
    _store(_kDismissed, dismissed);
  }
}
