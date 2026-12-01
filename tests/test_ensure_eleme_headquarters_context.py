import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from scripts.ensure_eleme_headquarters_context import expected_shop_ids


class SelectedScopeTest(unittest.TestCase):
    def test_wait_uses_selected_label_when_dashboard_url_is_generic(self):
        from scripts.ensure_eleme_headquarters_context import NATIONWIDE_SCOPE, wait_for_scope

        page = Mock()
        page.locator.return_value.all_inner_texts.side_effect = [
            [f"万象城店\n{NATIONWIDE_SCOPE}"],
            [NATIONWIDE_SCOPE.upper()],
        ]
        wait_for_scope(page, NATIONWIDE_SCOPE)
        page.wait_for_timeout.assert_called_once_with(500)
        page.wait_for_url.assert_not_called()


class ExpectedShopIdsTest(unittest.TestCase):
    def test_expected_shop_ids_are_unique_and_sorted(self):
        with tempfile.TemporaryDirectory() as directory:
            preview = Path(directory) / "preview.json"
            preview.write_text(
                json.dumps(
                    {
                        "rows": [
                            {"shopId": 524321320},
                            {"shopId": "166525463"},
                            {"shopId": 524321320},
                        ]
                    }
                ),
                encoding="utf-8",
            )

            self.assertEqual(expected_shop_ids(preview), ["166525463", "524321320"])

    def test_expected_shop_ids_reject_empty_preview(self):
        with tempfile.TemporaryDirectory() as directory:
            preview = Path(directory) / "preview.json"
            preview.write_text('{"rows": []}', encoding="utf-8")

            with self.assertRaisesRegex(RuntimeError, "没有 shopId"):
                expected_shop_ids(preview)


class ModernContextTest(unittest.TestCase):
    def test_switcher_retries_click_when_first_click_does_not_open_menu(self):
        from scripts.ensure_eleme_headquarters_context import open_switcher

        page, group = Mock(), Mock()
        page.locator.return_value.count.return_value = 0
        with patch(
            'scripts.ensure_eleme_headquarters_context.visible_locator',
            side_effect=[None] * 27 + [group],
        ):
            self.assertIs(open_switcher(page), group)
        self.assertEqual(page.locator.return_value.first.click.call_count, 2)

    def test_switcher_waits_for_group_without_closing_open_menu(self):
        from scripts.ensure_eleme_headquarters_context import open_switcher

        page, group = Mock(), Mock()
        page.locator.return_value.count.return_value = 1
        with patch(
            'scripts.ensure_eleme_headquarters_context.visible_locator',
            side_effect=[None, None, group],
        ):
            self.assertIs(open_switcher(page), group)
        page.locator.return_value.first.click.assert_not_called()

    def test_modern_brand_region_shop_and_all(self):
        from scripts.ensure_eleme_headquarters_context import choose_context
        brand = '/ACCOUNT_ROOT:6152949092/BRAND_ROOT:93331264'
        region = brand + '__RC_CASCADER_SPLIT__' + brand + '/BRANCH:95560305'
        for target in ['524321320', '93331264']:
            page = Mock()
            group, option = Mock(), Mock()
            group.get_attribute.return_value = brand
            page.locator.return_value.evaluate_all.return_value = [region]
            visible = [option] if target == '93331264' else [None, option]
            with patch('scripts.ensure_eleme_headquarters_context.open_switcher', return_value=group), patch('scripts.ensure_eleme_headquarters_context.visible_locator', side_effect=visible):
                choose_context(page, '93331264__RC_CASCADER_SPLIT__' + target, '**/expected/**')
            group.click.assert_called_once()
            option.click.assert_called_once()
            page.wait_for_url.assert_called_once_with('**/expected/**', wait_until='domcontentloaded', timeout=30000)

    def test_nationwide_option_can_arrive_after_brand_selection(self):
        from scripts.ensure_eleme_headquarters_context import choose_context
        page,group,option=Mock(),Mock(),Mock()
        group.get_attribute.return_value='/ACCOUNT_ROOT:6152949092/BRAND_ROOT:93331264'
        with patch('scripts.ensure_eleme_headquarters_context.open_switcher', return_value=group), patch('scripts.ensure_eleme_headquarters_context.visible_locator', side_effect=[None,None,option]):
            choose_context(page,'93331264__RC_CASCADER_SPLIT__93331264','**/expected/**')
        option.click.assert_called_once()
        self.assertEqual(sum(c.args==(200,) for c in page.wait_for_timeout.call_args_list),2)


if __name__ == "__main__":
    unittest.main()
