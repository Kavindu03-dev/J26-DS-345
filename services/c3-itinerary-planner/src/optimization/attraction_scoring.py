"""Shared request-preference scoring used by offline and provisional planning."""


def calculate_preference_score(row, tourist_preferences):
    matched = [float(tourist_preferences[category]) for category in tourist_preferences
               if category in row.index and row[category] == 1]
    return round(sum(matched) / len(matched), 2) if matched else 0.0
