-- name: SiteStats :one
-- Headline numbers shown on the home page.
SELECT
    (SELECT count(*) FROM persons WHERE NOT is_hidden AND publication_status = 'published')::bigint AS visible_persons,
    (SELECT count(*) FROM ratings)::bigint AS ratings,
    (SELECT count(*) FROM users WHERE is_active)::bigint AS users;

-- name: ListCategoriesWithVisibleCounts :many
-- Categories that have at least one visible person, for the home page category rail.
SELECT c.id, c.name, c.slug, count(p.id)::bigint AS person_count
FROM categories c
JOIN persons p ON p.category_id = c.id AND NOT p.is_hidden AND p.publication_status = 'published'
GROUP BY c.id
ORDER BY c.name;
