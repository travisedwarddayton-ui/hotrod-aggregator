// Read-model DTOs mirroring the FastAPI seam (api/main.py). The app consumes these only —
// it never touches Mongo or the graph (keeps the LangGraph-first / OpenClaw-browser-only rules).

class Stats {
  final int listings, active, historyRows, images, targets;
  final double imageMb;
  final Map<String, int> deltas;

  Stats({
    required this.listings,
    required this.active,
    required this.historyRows,
    required this.images,
    required this.targets,
    required this.imageMb,
    required this.deltas,
  });

  factory Stats.fromJson(Map<String, dynamic> j) => Stats(
        listings: j['listings'] ?? 0,
        active: j['active'] ?? 0,
        historyRows: j['history_rows'] ?? 0,
        images: j['images'] ?? 0,
        targets: j['targets'] ?? 0,
        imageMb: (j['image_mb'] ?? 0).toDouble(),
        deltas: Map<String, int>.from(j['deltas'] ?? {}),
      );
}

class Match {
  final bool isTarget, modernNamesake;
  final int score;
  final String? model;
  final String? tier;
  final List<String> strong, dealSignals;

  Match({
    required this.isTarget,
    required this.modernNamesake,
    required this.score,
    required this.model,
    required this.tier,
    required this.strong,
    required this.dealSignals,
  });

  factory Match.fromJson(Map<String, dynamic> j) {
    final mh = j['model_hit'] as Map<String, dynamic>?;
    return Match(
      isTarget: j['is_target'] ?? false,
      modernNamesake: j['modern_namesake'] ?? false,
      score: j['score'] ?? 0,
      model: mh?['model'],
      tier: mh?['value_tier'],
      strong: List<String>.from(j['strong'] ?? []),
      dealSignals: List<String>.from(j['deal_signals'] ?? []),
    );
  }
}

class Listing {
  final String identity;
  final String? postId, title, titleStatus, url, postedAt, source, neighborhood, city;
  final int? price, year, odometer;
  final bool active;
  final List<String> imageOids;
  final int imageUrlCount;
  final Match match;

  String get location => (neighborhood != null && neighborhood!.trim().isNotEmpty)
      ? neighborhood!
      : (city ?? '');

  // posted_at is ISO8601 (e.g. "2026-06-02T11:20:30-0400"). This is when the SELLER posted the ad
  // — used for the recency badge / "Newest" sort. (Not our discovery time; we don't expose that.)
  DateTime? get postedDate => postedAt == null ? null : DateTime.tryParse(postedAt!);

  Listing({
    required this.identity,
    required this.postId,
    required this.title,
    required this.titleStatus,
    required this.url,
    required this.postedAt,
    required this.source,
    required this.neighborhood,
    required this.city,
    required this.price,
    required this.year,
    required this.odometer,
    required this.active,
    required this.imageOids,
    required this.imageUrlCount,
    required this.match,
  });

  factory Listing.fromJson(Map<String, dynamic> j) => Listing(
        identity: j['identity'] ?? '',
        postId: j['post_id']?.toString(),
        title: j['title'],
        titleStatus: j['title_status'],
        url: j['url'],
        postedAt: j['posted_at'],
        source: j['source'],
        neighborhood: j['neighborhood'],
        city: j['city'],
        price: j['price'],
        year: j['year'],
        odometer: j['odometer'],
        active: j['active'] ?? true,
        imageOids: List<String>.from(j['image_oids'] ?? []),
        imageUrlCount: j['image_url_count'] ?? 0,
        match: Match.fromJson(j['match'] ?? {}),
      );
}
