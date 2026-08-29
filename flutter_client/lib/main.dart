import 'dart:async';
import 'package:flutter/material.dart';
import 'package:url_launcher/url_launcher.dart';
import 'api.dart';
import 'models.dart';
import 'prefs.dart';

void main() => runApp(const HotrodMonitorApp());

// Palette matched to the V Rides Garage "Car-Buying Dashboard" gameplan deck: warm near-black
// charcoal + antique gold, monochrome (the deck has no blue). Secondary accent is a muted bronze,
// replacing the off-brand ocean blue.
const _bg = Color(0xFF100D0B); // warm near-black charcoal (deck page background)
const _card = Color(0xFF1A1511); // warm dark panel (deck cards)
const _gold = Color(0xFFC9A24B); // antique gold (deck headline / $ figures / eyebrows)
const _bronze = Color(0xFFB08D57); // muted bronze secondary

// ---- recency helpers (the hunt is about freshness — "first to the deal wins") ----
String _age(DateTime? d) {
  if (d == null) return '';
  final diff = DateTime.now().difference(d);
  if (diff.inMinutes < 60) return '${diff.inMinutes.clamp(0, 59)}m ago';
  if (diff.inHours < 24) return '${diff.inHours}h ago';
  if (diff.inDays < 30) return '${diff.inDays}d ago';
  return '${(diff.inDays / 30).floor()}mo ago';
}

bool _isFresh(DateTime? d) =>
    d != null && DateTime.now().difference(d).inHours < 24;

class HotrodMonitorApp extends StatelessWidget {
  const HotrodMonitorApp({super.key});
  @override
  Widget build(BuildContext context) {
    return MaterialApp(
      title: 'V Rides Inventory',
      debugShowCheckedModeBanner: false,
      theme: ThemeData(
        useMaterial3: true,
        scaffoldBackgroundColor: _bg,
        colorScheme: ColorScheme.fromSeed(
            seedColor: _gold, brightness: Brightness.dark, surface: _card),
        cardColor: _card,
      ),
      home: const Dashboard(),
    );
  }
}

class Dashboard extends StatefulWidget {
  const Dashboard({super.key});
  @override
  State<Dashboard> createState() => _DashboardState();
}

class _DashboardState extends State<Dashboard> {
  final _api = ApiClient();
  final _prefs = Prefs();
  Stats? _stats;
  List<Listing> _items = [];
  int _tab = 0; // 0 = For Sale, 1 = Sold
  int _view = 0; // 0 = Brief (today's 10), 1 = Browse (everything)
  bool _targetsOnly = true; // dashboard is the buy-list: collectables only by default
  bool _savedOnly = false; // show only starred cars
  String? _sourceFilter; // null = all sources; else only this source
  String _sort = 'score'; // score | recent | price_desc | price_asc

  static const _sortLabels = {
    'score': 'Best match',
    'recent': 'Newest',
    'price_desc': 'Price: high → low',
    'price_asc': 'Price: low → high',
  };
  bool _loading = true;
  String? _error;
  Timer? _timer;

  @override
  void initState() {
    super.initState();
    _refresh();
    _timer = Timer.periodic(const Duration(seconds: 20), (_) => _refresh(silent: true));
  }

  @override
  void dispose() {
    _timer?.cancel();
    super.dispose();
  }

  Future<void> _refresh({bool silent = false}) async {
    if (!silent) setState(() => _loading = true);
    try {
      final stats = await _api.fetchStats();
      // Brief view always pulls the full buy-list (targets + a few stretch picks) regardless of the
      // collectables chip, so it can build the "6 exact + 4 stretch" digest.
      final items = await _api.fetchListings(
        status: _tab == 0 ? 'active' : 'inactive',
        sort: _sort,
        targetsOnly: _view == 0 ? false : _targetsOnly,
      );
      if (!mounted) return;
      setState(() {
        _stats = stats;
        _items = items;
        _loading = false;
        _error = null;
      });
    } catch (e) {
      if (!mounted) return;
      setState(() {
        _error = '$e';
        _loading = false;
      });
    }
  }

  // Sources actually present in the feed — drives the (self-hiding) source filter row.
  List<String> get _sources =>
      (_items.map((e) => e.source).whereType<String>().toSet().toList()..sort());

  int get _dismissedCount =>
      _items.where((l) => _prefs.isDismissed(l.identity)).length;

  // The list the grid actually renders: hunt-memory + filters + (Brief) curation applied client-side.
  List<Listing> get _visible {
    Iterable<Listing> v = _items;
    v = v.where((l) => _prefs.isDismissed(l.identity) == false);
    if (_savedOnly) v = v.where((l) => _prefs.isSaved(l.identity));
    if (_sourceFilter != null) v = v.where((l) => l.source == _sourceFilter);
    var list = v.toList();

    if (_view == 0) {
      // Brief = the "5am: here are your 10" digest. For Sale → 6 exact targets + 4 stretch picks,
      // ranked by match score. Sold → the 10 most recent comps.
      if (_tab == 0) {
        final byScore = [...list]
          ..sort((a, b) => b.match.score.compareTo(a.match.score));
        final targets = byScore.where((l) => l.match.isTarget).take(6).toList();
        final stretch = byScore.where((l) => !l.match.isTarget).take(4).toList();
        list = [...targets, ...stretch];
      } else {
        list = list.take(10).toList();
      }
    }
    return list;
  }

  void _toggleSave(Listing l) => setState(() => _prefs.toggleSaved(l.identity));

  void _dismiss(Listing l) {
    setState(() => _prefs.dismiss(l.identity));
    ScaffoldMessenger.of(context)
      ..hideCurrentSnackBar()
      ..showSnackBar(SnackBar(
        backgroundColor: _card,
        duration: const Duration(seconds: 3),
        content: Text('Dismissed ${l.title ?? "listing"}',
            maxLines: 1, overflow: TextOverflow.ellipsis),
        action: SnackBarAction(
          label: 'UNDO',
          textColor: _gold,
          onPressed: () => setState(() => _prefs.undismiss(l.identity)),
        ),
      ));
  }

  @override
  Widget build(BuildContext context) {
    final visible = _visible;
    return Scaffold(
      body: SafeArea(
        child: Column(children: [
          _topBar(),
          _controls(visible.length),
          if (_sources.length > 1) _sourceRow(),
          Expanded(
            child: _error != null
                ? _ErrorView(error: _error!, baseUrl: _api.baseUrl, onRetry: _refresh)
                : RefreshIndicator(
                    onRefresh: _refresh,
                    color: _gold,
                    child: _loading && _items.isEmpty
                        ? const Center(child: CircularProgressIndicator(color: _gold))
                        : visible.isEmpty
                            ? _emptyView()
                            : _grid(visible),
                  ),
          ),
        ]),
      ),
    );
  }

  Widget _topBar() {
    final s = _stats;
    return Container(
      padding: const EdgeInsets.fromLTRB(16, 14, 16, 10),
      decoration: BoxDecoration(
        color: _bg,
        border: Border(bottom: BorderSide(color: _gold.withValues(alpha: 0.35))),
      ),
      child: Row(children: [
        const Icon(Icons.local_fire_department, color: _gold, size: 26),
        const SizedBox(width: 10),
        Expanded(
          child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              mainAxisSize: MainAxisSize.min,
              children: [
                const Text('V Rides · Today’s Inventory',
                    maxLines: 1,
                    overflow: TextOverflow.ellipsis,
                    style: TextStyle(
                        fontWeight: FontWeight.w800, fontSize: 18, letterSpacing: 0.2)),
                Text('the treasure hunt — first to the deal wins',
                    maxLines: 1,
                    overflow: TextOverflow.ellipsis,
                    style: TextStyle(fontSize: 11, color: Colors.white.withValues(alpha: 0.4))),
              ]),
        ),
        if (s != null) ...[
          _miniStat('${s.targets}', 'targets', _gold),
          _miniStat('${s.active}', 'for sale', Colors.white),
          if (_prefs.saved.isNotEmpty)
            _miniStat('${_prefs.saved.length}', 'saved', _bronze),
        ],
        IconButton(onPressed: _refresh, icon: const Icon(Icons.refresh), color: Colors.white70),
        Container(
          width: 8,
          height: 8,
          margin: const EdgeInsets.only(left: 2),
          decoration: const BoxDecoration(color: Colors.greenAccent, shape: BoxShape.circle),
        ),
      ]),
    );
  }

  Widget _miniStat(String v, String l, Color c) => Padding(
        padding: const EdgeInsets.symmetric(horizontal: 10),
        child: Column(mainAxisSize: MainAxisSize.min, children: [
          Text(v, style: TextStyle(fontWeight: FontWeight.w800, fontSize: 18, color: c)),
          Text(l, style: TextStyle(fontSize: 10, color: Colors.white.withValues(alpha: 0.45))),
        ]),
      );

  Widget _controls(int shownCount) {
    // Wrap (not Row): on a narrow / phone window the controls flow onto more lines instead of being
    // clipped off-screen. Benny hunts one-handed on his phone, so everything must reflow.
    return Padding(
      padding: const EdgeInsets.fromLTRB(12, 10, 12, 6),
      child: Wrap(
        spacing: 10,
        runSpacing: 8,
        crossAxisAlignment: WrapCrossAlignment.center,
        children: [
          // Brief (the 5am "here are your 10" digest) vs Browse (the whole feed).
          SegmentedButton<int>(
            style: _segStyle(),
            segments: const [
              ButtonSegment(value: 0, label: Text('Brief'), icon: Icon(Icons.bolt, size: 16)),
              ButtonSegment(value: 1, label: Text('Browse'), icon: Icon(Icons.grid_view, size: 16)),
            ],
            selected: {_view},
            onSelectionChanged: (s) {
              setState(() => _view = s.first);
              _refresh();
            },
          ),
          SegmentedButton<int>(
            style: _segStyle(),
            segments: const [
              ButtonSegment(value: 0, label: Text('For Sale'), icon: Icon(Icons.sell, size: 16)),
              ButtonSegment(value: 1, label: Text('Sold'), icon: Icon(Icons.gavel, size: 16)),
            ],
            selected: {_tab},
            onSelectionChanged: (s) {
              setState(() => _tab = s.first);
              _refresh();
            },
          ),
          // Collectables filter only applies in Browse — Brief curates its own mix.
          if (_view == 1)
            FilterChip(
              selected: _targetsOnly,
              label: Text(_targetsOnly ? 'Collectables only' : 'Showing all'),
              avatar: Icon(Icons.local_fire_department,
                  size: 16, color: _targetsOnly ? _gold : Colors.white54),
              selectedColor: _gold.withValues(alpha: 0.22),
              checkmarkColor: _gold,
              onSelected: (v) {
                setState(() => _targetsOnly = v);
                _refresh();
              },
            ),
          FilterChip(
            selected: _savedOnly,
            label: const Text('Saved'),
            avatar: Icon(Icons.bookmark,
                size: 16, color: _savedOnly ? _gold : Colors.white54),
            selectedColor: _gold.withValues(alpha: 0.22),
            checkmarkColor: _gold,
            onSelected: (v) => setState(() => _savedOnly = v),
          ),
          _sortButton(),
          if (_dismissedCount > 0)
            TextButton.icon(
              onPressed: () => setState(() {
                for (final l in _items) {
                  _prefs.undismiss(l.identity);
                }
              }),
              icon: const Icon(Icons.restore_from_trash, size: 15, color: Colors.white38),
              label: Text('restore $_dismissedCount',
                  style: const TextStyle(color: Colors.white38, fontSize: 12)),
            ),
          Text('$shownCount cars',
              style: TextStyle(color: Colors.white.withValues(alpha: 0.5), fontSize: 12)),
        ],
      ),
    );
  }

  ButtonStyle _segStyle() => ButtonStyle(
        visualDensity: VisualDensity.compact,
        backgroundColor: WidgetStateProperty.resolveWith((st) =>
            st.contains(WidgetState.selected) ? _gold.withValues(alpha: 0.18) : _card),
      );

  Widget _sourceRow() {
    return SizedBox(
      height: 38,
      child: ListView(
        scrollDirection: Axis.horizontal,
        padding: const EdgeInsets.fromLTRB(12, 0, 12, 4),
        children: [
          _sourceChip('All', null),
          for (final s in _sources) _sourceChip(s, s),
        ],
      ),
    );
  }

  Widget _sourceChip(String label, String? value) {
    final sel = _sourceFilter == value;
    return Padding(
      padding: const EdgeInsets.only(right: 8),
      child: ChoiceChip(
        selected: sel,
        label: Text(label[0].toUpperCase() + label.substring(1)),
        labelStyle: TextStyle(
            fontSize: 12, color: sel ? _gold : Colors.white70, fontWeight: FontWeight.w600),
        backgroundColor: _card,
        selectedColor: _gold.withValues(alpha: 0.2),
        side: BorderSide(color: sel ? _gold.withValues(alpha: 0.6) : Colors.white12),
        showCheckmark: false,
        onSelected: (_) => setState(() => _sourceFilter = value),
      ),
    );
  }

  Widget _sortButton() => PopupMenuButton<String>(
        initialValue: _sort,
        tooltip: 'Sort listings',
        color: _card,
        onSelected: (v) {
          setState(() => _sort = v);
          _refresh();
        },
        itemBuilder: (_) => [
          for (final e in _sortLabels.entries)
            PopupMenuItem(value: e.key, child: Text(e.value)),
        ],
        child: Container(
          padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 8),
          decoration: BoxDecoration(
            color: _card,
            borderRadius: BorderRadius.circular(20),
            border: Border.all(color: _gold.withValues(alpha: 0.45)),
          ),
          child: Row(mainAxisSize: MainAxisSize.min, children: [
            const Icon(Icons.swap_vert, size: 16, color: _gold),
            const SizedBox(width: 6),
            Text(_sortLabels[_sort]!,
                style: const TextStyle(
                    color: Colors.white, fontSize: 12, fontWeight: FontWeight.w600)),
            const Icon(Icons.arrow_drop_down, size: 18, color: Colors.white70),
          ]),
        ),
      );

  Widget _grid(List<Listing> items) {
    return GridView.builder(
      padding: const EdgeInsets.fromLTRB(12, 4, 12, 16),
      gridDelegate: const SliverGridDelegateWithMaxCrossAxisExtent(
        maxCrossAxisExtent: 300,
        mainAxisExtent: 320,
        crossAxisSpacing: 12,
        mainAxisSpacing: 12,
      ),
      itemCount: items.length,
      itemBuilder: (ctx, i) => InventoryTile(
        listing: items[i],
        api: _api,
        sold: _tab == 1,
        saved: _prefs.isSaved(items[i].identity),
        onSave: () => _toggleSave(items[i]),
        onDismiss: () => _dismiss(items[i]),
      ),
    );
  }

  Widget _emptyView() {
    final sold = _tab == 1;
    final msg = _savedOnly
        ? 'No saved cars yet'
        : sold
            ? 'No sold comps yet'
            : (_view == 1 && _targetsOnly
                ? 'No collectables in inventory yet'
                : 'No inventory yet');
    return ListView(children: [
      const SizedBox(height: 100),
      Icon(_savedOnly ? Icons.bookmark_border : (sold ? Icons.gavel : Icons.directions_car_filled),
          size: 56, color: Colors.white.withValues(alpha: 0.25)),
      const SizedBox(height: 12),
      Center(
        child: Text(msg,
            style: TextStyle(color: Colors.white.withValues(alpha: 0.55), fontSize: 16)),
      ),
      const SizedBox(height: 6),
      Center(
        child: Text(
          _savedOnly
              ? 'Tap the bookmark on a car to save it here'
              : sold
                  ? 'Sold comps populate from disappearance tracking + BaT/eBay (P4)'
                  : 'Run the collector:  python run_portland.py --store mongo',
          textAlign: TextAlign.center,
          style: TextStyle(color: Colors.white.withValues(alpha: 0.35), fontSize: 12),
        ),
      ),
    ]);
  }
}

class InventoryTile extends StatelessWidget {
  final Listing listing;
  final ApiClient api;
  final bool sold;
  final bool saved;
  final VoidCallback onSave;
  final VoidCallback onDismiss;
  const InventoryTile({
    super.key,
    required this.listing,
    required this.api,
    required this.saved,
    required this.onSave,
    required this.onDismiss,
    this.sold = false,
  });

  bool get _isTarget => listing.match.isTarget;

  @override
  Widget build(BuildContext context) {
    final l = listing;
    final fresh = _isFresh(l.postedDate);
    return InkWell(
      borderRadius: BorderRadius.circular(14),
      onTap: l.url == null
          ? null
          : () => launchUrl(Uri.parse(l.url!), mode: LaunchMode.externalApplication),
      child: Container(
        decoration: BoxDecoration(
          color: _card,
          borderRadius: BorderRadius.circular(14),
          border: Border.all(
              color: _isTarget ? _gold.withValues(alpha: 0.65) : Colors.white10,
              width: _isTarget ? 1.4 : 1),
          boxShadow: _isTarget
              ? [BoxShadow(color: _gold.withValues(alpha: 0.18), blurRadius: 14, spreadRadius: -2)]
              : null,
        ),
        clipBehavior: Clip.antiAlias,
        child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
          // ---- photos (the signal is visual — swipe through all of them) ----
          Expanded(
            child: Stack(fit: StackFit.expand, children: [
              _Gallery(oids: l.imageOids, api: api),
              // top gradient for legibility of the badges
              Positioned(
                  top: 0,
                  left: 0,
                  right: 0,
                  child: Container(
                    height: 50,
                    decoration: BoxDecoration(
                        gradient: LinearGradient(
                            begin: Alignment.topCenter,
                            end: Alignment.bottomCenter,
                            colors: [Colors.black.withValues(alpha: 0.55), Colors.transparent])),
                  )),
              // top-left: source + (target) chips, stacked
              Positioned(
                  top: 8,
                  left: 8,
                  child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                    _badge(l.source ?? 'src', bg: Colors.black54),
                    if (fresh) ...[
                      const SizedBox(height: 4),
                      _badge('● NEW', bg: Colors.greenAccent.withValues(alpha: 0.9), fg: Colors.black, small: true),
                    ],
                    if (_isTarget) ...[
                      const SizedBox(height: 4),
                      _badge(
                          '🔥 ${l.match.model ?? "HOT ROD"}${l.match.tier != null ? " · ${l.match.tier!.toUpperCase()}" : ""}',
                          bg: _gold,
                          fg: Colors.black),
                    ],
                  ])),
              // top-right: hunt-memory actions (save / dismiss)
              Positioned(
                  top: 4,
                  right: 4,
                  child: Row(children: [
                    _circleBtn(saved ? Icons.bookmark : Icons.bookmark_border,
                        saved ? _gold : Colors.white, onSave),
                    _circleBtn(Icons.close, Colors.white70, onDismiss),
                  ])),
              // bottom gradient + price + score
              Positioned(
                  bottom: 0,
                  left: 0,
                  right: 0,
                  child: Container(
                    height: 64,
                    decoration: BoxDecoration(
                        gradient: LinearGradient(
                            begin: Alignment.bottomCenter,
                            end: Alignment.topCenter,
                            colors: [Colors.black.withValues(alpha: 0.8), Colors.transparent])),
                  )),
              Positioned(
                  bottom: 8,
                  left: 10,
                  child: Text(
                    l.price != null ? '\$${_money(l.price!)}' : '—',
                    style: const TextStyle(
                        color: _gold,
                        fontWeight: FontWeight.w900,
                        fontSize: 22,
                        shadows: [Shadow(color: Colors.black, blurRadius: 6)]),
                  )),
              Positioned(bottom: 10, right: 10, child: _scorePill()),
            ]),
          ),
          // ---- caption ----
          Padding(
            padding: const EdgeInsets.fromLTRB(10, 8, 10, 10),
            child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
              Text(l.title ?? '(no title)',
                  maxLines: 1,
                  overflow: TextOverflow.ellipsis,
                  style: const TextStyle(fontWeight: FontWeight.w600, fontSize: 13)),
              const SizedBox(height: 4),
              Row(children: [
                if (l.year != null) ...[
                  Text('${l.year}',
                      style: TextStyle(color: Colors.white.withValues(alpha: 0.6), fontSize: 11)),
                  const SizedBox(width: 8),
                ],
                Icon(Icons.place, size: 11, color: Colors.white.withValues(alpha: 0.35)),
                const SizedBox(width: 2),
                Expanded(
                    child: Text(l.location,
                        maxLines: 1,
                        overflow: TextOverflow.ellipsis,
                        style: TextStyle(color: Colors.white.withValues(alpha: 0.45), fontSize: 11))),
                if (l.postedDate != null) ...[
                  Text(_age(l.postedDate),
                      style: TextStyle(
                          color: _isFresh(l.postedDate)
                              ? Colors.greenAccent.withValues(alpha: 0.8)
                              : Colors.white.withValues(alpha: 0.4),
                          fontSize: 10,
                          fontWeight: FontWeight.w600)),
                  const SizedBox(width: 4),
                ],
                Icon(Icons.open_in_new, size: 12, color: Colors.white.withValues(alpha: 0.3)),
              ]),
              // why it matched: his own keywords (match.strong) + deal signals
              if (l.match.strong.isNotEmpty || l.match.dealSignals.isNotEmpty) ...[
                const SizedBox(height: 6),
                SizedBox(
                  height: 20,
                  child: ListView(scrollDirection: Axis.horizontal, children: [
                    for (final d in l.match.dealSignals.take(2))
                      Padding(
                        padding: const EdgeInsets.only(right: 4),
                        child: _badge(d, bg: Colors.redAccent.withValues(alpha: 0.85), small: true),
                      ),
                    for (final k in l.match.strong.take(4))
                      Padding(
                        padding: const EdgeInsets.only(right: 4),
                        child: _keyChip(k),
                      ),
                  ]),
                ),
              ],
            ]),
          ),
        ]),
      ),
    );
  }

  Widget _circleBtn(IconData ic, Color c, VoidCallback onTap) => Padding(
        padding: const EdgeInsets.only(left: 4),
        child: Material(
          color: Colors.black.withValues(alpha: 0.5),
          shape: const CircleBorder(),
          child: InkWell(
            customBorder: const CircleBorder(),
            onTap: onTap,
            child: Padding(padding: const EdgeInsets.all(6), child: Icon(ic, size: 17, color: c)),
          ),
        ),
      );

  // his own search words ("matching numbers", "LT4", ...) — gold outline so trust in the score is legible
  Widget _keyChip(String t) => Container(
        padding: const EdgeInsets.symmetric(horizontal: 6, vertical: 2),
        decoration: BoxDecoration(
          color: _gold.withValues(alpha: 0.12),
          borderRadius: BorderRadius.circular(7),
          border: Border.all(color: _gold.withValues(alpha: 0.5)),
        ),
        child: Text(t,
            style: const TextStyle(color: _gold, fontSize: 10, fontWeight: FontWeight.w700)),
      );

  Widget _scorePill() {
    final s = listing.match.score;
    final c = s >= 70 ? _gold : (s >= 40 ? _bronze : Colors.white38);
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 7, vertical: 3),
      decoration: BoxDecoration(
          color: Colors.black.withValues(alpha: 0.6),
          borderRadius: BorderRadius.circular(8),
          border: Border.all(color: c.withValues(alpha: 0.7))),
      child: Text('$s', style: TextStyle(color: c, fontWeight: FontWeight.w800, fontSize: 12)),
    );
  }

  Widget _badge(String t,
          {Color bg = Colors.black54, Color fg = Colors.white, bool small = false}) =>
      Container(
        padding: EdgeInsets.symmetric(horizontal: small ? 6 : 8, vertical: small ? 2 : 4),
        decoration: BoxDecoration(color: bg, borderRadius: BorderRadius.circular(7)),
        child: Text(t,
            style: TextStyle(color: fg, fontSize: small ? 10 : 11, fontWeight: FontWeight.w700)),
      );

  static String _money(int n) {
    final s = n.toString();
    final b = StringBuffer();
    for (int i = 0; i < s.length; i++) {
      if (i > 0 && (s.length - i) % 3 == 0) b.write(',');
      b.write(s[i]);
    }
    return b.toString();
  }
}

class _ErrorView extends StatelessWidget {
  final String error, baseUrl;
  final VoidCallback onRetry;
  const _ErrorView({required this.error, required this.baseUrl, required this.onRetry});
  @override
  Widget build(BuildContext context) {
    return ListView(children: [
      const SizedBox(height: 110),
      const Icon(Icons.cloud_off, size: 56, color: Colors.white24),
      const SizedBox(height: 12),
      Center(child: Text('Cannot reach API at $baseUrl', style: const TextStyle(color: Colors.white70))),
      const SizedBox(height: 6),
      Center(child: Text(error, style: TextStyle(color: Colors.white.withValues(alpha: 0.4), fontSize: 12))),
      const SizedBox(height: 16),
      Center(child: FilledButton(onPressed: onRetry, child: const Text('Retry'))),
    ]);
  }
}

// Swipeable photo gallery for one listing — most cars carry ~5 photos and the buy/no-buy signal is
// visual, so let Benny flick through them on the card without opening the ad.
class _Gallery extends StatefulWidget {
  final List<String> oids;
  final ApiClient api;
  const _Gallery({required this.oids, required this.api});
  @override
  State<_Gallery> createState() => _GalleryState();
}

class _GalleryState extends State<_Gallery> {
  final _pc = PageController();
  int _i = 0;

  @override
  void dispose() {
    _pc.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final oids = widget.oids.take(8).toList();
    if (oids.isEmpty) {
      return Container(
          color: Colors.black26,
          child: const Icon(Icons.no_photography, color: Colors.white24, size: 40));
    }
    return Stack(fit: StackFit.expand, children: [
      PageView.builder(
        controller: _pc,
        itemCount: oids.length,
        onPageChanged: (v) => setState(() => _i = v),
        itemBuilder: (_, i) => Image.network(
          widget.api.imageUrl(oids[i]),
          fit: BoxFit.cover,
          loadingBuilder: (c, w, p) => p == null
              ? w
              : Container(
                  color: Colors.black26,
                  child: const Center(
                      child: SizedBox(
                          width: 22,
                          height: 22,
                          child: CircularProgressIndicator(strokeWidth: 2, color: _bronze)))),
          errorBuilder: (_, __, ___) => Container(
              color: Colors.black26, child: const Icon(Icons.broken_image, color: Colors.white24)),
        ),
      ),
      if (oids.length > 1)
        Positioned(
          bottom: 7,
          left: 0,
          right: 0,
          child: Row(mainAxisAlignment: MainAxisAlignment.center, children: [
            for (int k = 0; k < oids.length; k++)
              Container(
                width: 6,
                height: 6,
                margin: const EdgeInsets.symmetric(horizontal: 2),
                decoration: BoxDecoration(
                  shape: BoxShape.circle,
                  color: k == _i ? _gold : Colors.white38,
                  boxShadow: const [BoxShadow(color: Colors.black54, blurRadius: 2)],
                ),
              ),
          ]),
        ),
    ]);
  }
}
