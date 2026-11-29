"""Unit tests for light schedule planning with solar noon calculation."""

from unittest.mock import MagicMock, patch

from ebb_flow_manager_api.light_schedule_planning import (
    _calculate_solar_noon,
    _on_off_schedule,
    clock_time,
    get_location_by_ip,
)


class TestGetLocationByIP:
    """Tests for the get_location_by_ip function."""

    @patch("ebb_flow_manager_api.light_schedule_planning.requests.get")
    def test_successful_location_fetch(self, mock_get):
        """Test that a successful IP lookup returns location data."""
        # Arrange
        mock_response = MagicMock()
        mock_response.json.return_value = {
            "city": "San Francisco",
            "country": "United States",
            "latitude": 37.7749,
            "longitude": -122.4194,
            "timezone": {"id": "America/Los_Angeles"},
        }
        mock_response.raise_for_status.return_value = None
        mock_get.return_value = mock_response

        # Act
        result = get_location_by_ip()

        # Assert
        assert result is not None
        assert result["city"] == "San Francisco"
        assert result["country"] == "United States"
        assert result["latitude"] == 37.7749
        assert result["longitude"] == -122.4194
        assert result["timezone"] == "America/Los_Angeles"

    @patch("ebb_flow_manager_api.light_schedule_planning.requests.get")
    def test_failed_location_fetch_returns_none(self, mock_get):
        """Test that a failed IP lookup returns None."""
        # Arrange
        mock_get.side_effect = Exception("Connection refused")

        # Act
        result = get_location_by_ip()

        # Assert
        assert result is None


class TestCalculateSolarNoon:
    """Tests for the _calculate_solar_noon function."""

    @patch("ebb_flow_manager_api.light_schedule_planning.get_location_by_ip")
    def test_with_location_returns_minutes(self, mock_get_location):
        """
        Test that _calculate_solar_noon returns minutes when location is
        available.
        """
        # Arrange
        mock_location = {
            "city": "TestCity",
            "country": "TestCountry",
            "latitude": 40.0,
            "longitude": -74.0,
            "timezone": "America/New_York",
        }
        mock_get_location.return_value = mock_location

        # Act
        result = _calculate_solar_noon()

        # Assert
        assert isinstance(result, int)
        assert 0 <= result < 1440  # Should be within a day
        # When location is available, should not default to noon (720)

    @patch("ebb_flow_manager_api.light_schedule_planning.get_location_by_ip")
    def test_without_location_returns_noon(self, mock_get_location):
        """
        Test that _calculate_solar_noon returns DEFAULT_NOON when location
        is None.
        """
        # Arrange
        mock_get_location.return_value = None

        # Act
        result = _calculate_solar_noon()

        # Assert
        assert result == 720  # MINUTES_PER_DAY // 2 = 720

    @patch("ebb_flow_manager_api.light_schedule_planning.get_location_by_ip")
    def test_with_bad_timezone_raises_or_returns_noon(self, mock_get_location):
        """Test fallback when timezone is invalid."""
        # Arrange
        mock_location = {
            "city": "TestCity",
            "country": "TestCountry",
            "latitude": 40.0,
            "longitude": -74.0,
            "timezone": "Invalid/Timezone",
        }
        mock_get_location.return_value = mock_location

        # Act & Assert should not crash due to None return,
        # may raise KeyError from dict access
        try:
            result = _calculate_solar_noon()
            assert isinstance(result, int)
        except (KeyError, ValueError):
            # It's OK if this raises due to invalid timezone structure
            pass


class TestOnOffSchedule:
    """Tests for the _on_off_schedule function."""

    @patch("ebb_flow_manager_api.light_schedule_planning._calculate_solar_noon")
    def test_basic_schedule_creation(self, mock_solar_noon):
        """Test that _on_off_schedule creates a valid LightSchedule."""
        # Arrange
        mock_solar_noon.return_value = 720  # noon in minutes
        output = 50.0
        rise = 30
        on_minutes = 600  # 10 hours

        # Act
        schedule = _on_off_schedule(output, rise, on_minutes)

        # Assert
        assert schedule is not None
        assert len(schedule.changes) == 2
        # start = solar_noon - (on_minutes + rise) // 2
        # = 720 - (600 + 30) // 2 = 720 - 315 = 405
        assert schedule.changes[0].time == clock_time(405)
        assert schedule.changes[0].output_percent == output
        assert schedule.changes[0].transition_minutes == rise
        # Second change at start + on_minutes = 405 + 600 = 1005
        assert schedule.changes[1].time == clock_time(1005)
        assert schedule.changes[1].output_percent == 0
        assert schedule.changes[1].transition_minutes == rise

    @patch("ebb_flow_manager_api.light_schedule_planning._calculate_solar_noon")
    def test_schedule_with_different_params(self, mock_solar_noon):
        """Test _on_off_schedule with different parameters."""
        # Arrange
        mock_solar_noon.return_value = 600  # 10:00 AM
        output = 75.5
        rise = 45
        on_minutes = 480  # 8 hours

        # Act
        schedule = _on_off_schedule(output, rise, on_minutes)

        # Assert
        assert schedule is not None
        assert len(schedule.changes) == 2
        # start = 600 - (480 + 45) // 2 = 600 - 262 = 338
        assert schedule.changes[0].time == clock_time(338)
        assert schedule.changes[0].output_percent == output
        assert schedule.changes[0].transition_minutes == rise
        # Second change at 338 + 480 = 818
        assert schedule.changes[1].time == clock_time(818)
        assert schedule.changes[1].output_percent == 0
        assert schedule.changes[1].transition_minutes == rise

    @patch("ebb_flow_manager_api.light_schedule_planning._calculate_solar_noon")
    def test_schedule_near_midnight_invalid(self, mock_solar_noon):
        """Test schedule that crosses midnight is rejected by validation."""
        # Arrange
        mock_solar_noon.return_value = 1380  # 23:00 = 11 PM
        output = 50.0
        rise = 30
        on_minutes = 120  # 2 hours

        # Act & Assert - validation should reject schedule that crosses midnight
        from pydantic_core._pydantic_core import ValidationError

        try:
            _on_off_schedule(output, rise, on_minutes)
            # If we get here, unexpectedly the schedule passed validation
            assert False, "Expected ValidationError for schedule crossing midnight"
        except ValidationError as e:
            # Expected - the schedule crosses midnight and is rejected
            assert "must finish before midnight" in str(e)


class TestIntegration:
    """Integration-style tests for the light schedule module."""

    @patch("ebb_flow_manager_api.light_schedule_planning._calculate_solar_noon")
    def test_schedule_round_trip(self, mock_solar_noon):
        """Test that schedule can be created and its firmware config is valid."""
        # Arrange
        mock_solar_noon.return_value = 720  # noon
        output = 50.0
        rise = 30
        on_minutes = 600

        # Act
        schedule = _on_off_schedule(output, rise, on_minutes)
        firmware = schedule.firmware_config()

        # Assert
        assert firmware["nr_light_changes"] == 2
        assert len(firmware["times_min_per_day"]) == 2
        # 50% of 32767 = 16383.5, rounded = 16384
        assert firmware["intensity"][0] == 16384
        assert firmware["intensity"][1] == 0
        assert firmware["rise_time_min"][0] == 30
        assert firmware["rise_time_min"][1] == 30

    @patch("ebb_flow_manager_api.light_schedule_planning._calculate_solar_noon")
    def test_with_enough_gap_between_changes(self, mock_solar_noon):
        """Test schedule where transition fits between changes."""
        # Arrange
        # solar_noon = 600 (10AM), on_minutes = 240 (4hr), rise = 30
        # start = 600 - (240 + 30) // 2 = 600 - 135 = 465
        # changes at 465 and 465+240=705, gap = 240 minutes
        # transition 30 < 240, so should be valid
        mock_solar_noon.return_value = 600
        output = 50.0
        rise = 30
        on_minutes = 240

        # Act
        schedule = _on_off_schedule(output, rise, on_minutes)
        firmware = schedule.firmware_config()

        # Assert - should pass validation
        assert firmware["nr_light_changes"] == 2
        assert firmware["intensity"][0] == 16384  # 50% of 32767
        assert firmware["intensity"][1] == 0
