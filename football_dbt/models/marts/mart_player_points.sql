{{
    config(
        materialized='table'
    )
}}

with gw as (
    select * from {{ ref('int_manager_picks') }}
),

-- team (and name/position) as of the player's latest gameweek, so a
-- mid-season transfer doesn't split the player into one row per club
latest as (
    select distinct on (player_id)
        player_id,
        player_name,
        player_position,
        team,
        price,
        selected_by_percent
    from gw
    order by player_id asc, gw desc
),

aggregated as (
    select
        player_id,
        count(gw) as games_played,
        sum(total_points) as total_points,
        avg(total_points) as avg_points_per_gw,
        sum(minutes) as total_minutes,
        avg(minutes) as avg_minutes,
        sum(goals_scored) as total_goals,
        sum(assists) as total_assists,
        sum(clean_sheets) as total_clean_sheets,
        sum(bonus) as total_bonus,
        avg(expected_goals) as avg_xg,
        avg(expected_assists) as avg_xa,
        sum(case when was_home then total_points else 0 end) as home_points,
        sum(case when not was_home then total_points else 0 end) as away_points,
        avg(case when was_home then total_points end) as avg_home_points,
        avg(case when not was_home then total_points end) as avg_away_points
    from gw
    group by player_id
),

final as (
    select
        l.player_id,
        l.player_name,
        l.player_position,
        l.team,
        l.price,
        l.selected_by_percent,
        a.games_played,
        a.total_points,
        a.avg_points_per_gw,
        a.total_minutes,
        a.avg_minutes,
        a.total_goals,
        a.total_assists,
        a.total_clean_sheets,
        a.total_bonus,
        a.avg_xg,
        a.avg_xa,
        a.home_points,
        a.away_points,
        a.avg_home_points,
        a.avg_away_points
    from aggregated as a
    inner join latest as l
        on a.player_id = l.player_id
)

select * from final
