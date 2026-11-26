import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import replyhandler
from routers.flow_endpoint import is_valid_delivery_address, resolve_customer_details
from services import telegram_service


def run_sync(coro):
    """Drive an async coroutine synchronously without creating an OS socketpair event loop."""
    try:
        while True:
             yielded = coro.send(None)
             # If an AsyncMock or future-like object is yielded, step it
             if hasattr(yielded, "__await__"):
                 sub = yielded.__await__()
                 try:
                     next(sub)
                 except StopIteration:
                     pass
    except StopIteration as exc:
        return exc.value


class FakeScalarResult:
    def __init__(self, items):
        self._items = list(items)

    def first(self):
        return self._items[0] if self._items else None

    def all(self):
        return list(self._items)


class FakeExecResult:
    def __init__(self, items=None):
        self._items = items or []

    def scalars(self):
        return FakeScalarResult(self._items)


class TestFoodOrderCancelAndAIIntent(unittest.TestCase):
    def setUp(self):
        replyhandler._chat_memory.clear()

    def test_1_address_validation_blocks_placeholders(self):
        for bad in [
            "New address",
            "new address",
            "Customer Address",
            "Address confirmed at delivery",
            "none",
            "null",
            "undefined",
            "",
            None,
            "123",
        ]:
            self.assertFalse(is_valid_delivery_address(bad), f"Expected {bad!r} to be invalid")
        self.assertTrue(is_valid_delivery_address("14 Admiralty Way, Lekki"))
        self.assertTrue(is_valid_delivery_address("34 Oworo Street beside Shukura Hospital"))

    def test_2_resolve_customer_details_ignores_new_address_and_flow_has_flag(self):
        fake_user = SimpleNamespace(
            name="Ayomide",
            address="New address",
            display_phone_number="2348147001660",
            wa_id="2348147001660",
            is_deleted=False,
        )
        fake_bad_order = SimpleNamespace(
            package_image_id="FOOD_ORDER",
            dropoff_location_name="New address",
            pickup_location_name="Madam G Restaurant, Lagos",
            recipient_phone_number="2348147001660",
        )
        db = AsyncMock()
        db.execute = AsyncMock(
            side_effect=[
                FakeExecResult([fake_user]),
                FakeExecResult([fake_bad_order]),
            ]
        )

        is_reg, cust_name, saved_addr, saved_phone = run_sync(
            resolve_customer_details("2348147001660", db)
        )
        self.assertTrue(is_reg)
        self.assertEqual(cust_name, "Ayomide")
        self.assertEqual(saved_addr, "")

        # Verify send_food_order_flow sends CONFIRM_ADDRESS_SCREEN with has_saved_address=False when saved_addr is empty
        with patch(
            "routers.flow_endpoint.resolve_customer_details",
            new=AsyncMock(return_value=(True, "Ayomide", "", "2348147001660")),
        ), patch(
            "routers.flow_endpoint.get_restaurant_out_of_stock",
            new=AsyncMock(return_value=[]),
        ), patch.object(replyhandler, "send_custom_flow", new=AsyncMock()) as mock_flow:
            run_sync(
                replyhandler.send_food_order_flow("2348147001660", "auth", "http://graph", db=db)
            )
            self.assertEqual(mock_flow.call_args.kwargs["screen_name"], "CONFIRM_ADDRESS_SCREEN")
            self.assertFalse(mock_flow.call_args.kwargs["flow_data"]["has_saved_address"])
            self.assertEqual(mock_flow.call_args.kwargs["flow_data"]["use_previous"], "no")
            self.assertFalse(
                is_valid_delivery_address(mock_flow.call_args.kwargs["flow_data"]["saved_address"])
            )

        # Verify send_food_order_flow sends CONFIRM_ADDRESS_SCREEN with has_saved_address=True when valid
        with patch(
            "routers.flow_endpoint.resolve_customer_details",
            new=AsyncMock(
                return_value=(True, "Ayomide", "14 Admiralty Way, Lekki", "2348147001660")
            ),
        ), patch(
            "routers.flow_endpoint.get_restaurant_out_of_stock",
            new=AsyncMock(return_value=[]),
        ), patch.object(replyhandler, "send_custom_flow", new=AsyncMock()) as mock_flow:
            run_sync(
                replyhandler.send_food_order_flow("2348147001660", "auth", "http://graph", db=db)
            )
            self.assertEqual(mock_flow.call_args.kwargs["screen_name"], "CONFIRM_ADDRESS_SCREEN")
            self.assertTrue(mock_flow.call_args.kwargs["flow_data"]["has_saved_address"])
            self.assertEqual(
                mock_flow.call_args.kwargs["flow_data"]["saved_address"],
                "14 Admiralty Way, Lekki",
            )

    def test_3_chat_memory_records_bot_messages_and_normalizes_numbers(self):
        with patch("replyhandler.httpx.AsyncClient") as mock_client_cls:
            mock_client = AsyncMock()
            mock_client.post = AsyncMock(return_value=SimpleNamespace(status_code=200, text="ok"))
            mock_client_cls.return_value.__aenter__.return_value = mock_client

            run_sync(
                replyhandler.send_custom_message(
                    "+2348147001660",
                    "🍽️ *Order Confirmed from Madam G Restaurant!*",
                    "auth",
                    "http://graph",
                )
            )

        history = replyhandler.get_user_chat_memory("2348147001660")
        self.assertEqual(len(history), 1)
        self.assertEqual(history[0]["role"], "assistant")
        self.assertIn("Order Confirmed from Madam G Restaurant", history[0]["content"])

    def test_4_cancel_food_order_notifies_rider_and_restaurant_and_handles_paid(self):
        food_order = SimpleNamespace(
            order_number="2FY2AQA-1ZMTYGH",
            status="confirmed",
            delivery_progression_status=None,
            package_image_id="FOOD_ORDER",
            payment_status="paid",
            paid_amount=3000,
            rider_wa_number="2348099999999",
            pickup_location_name="Madam G Restaurant, Lagos",
            sender_wa_number="2348147001660",
        )
        db = AsyncMock()
        db.execute = AsyncMock(return_value=FakeExecResult([food_order]))

        with patch.object(replyhandler, "send_custom_message", new=AsyncMock()) as mock_send, patch.object(
            telegram_service, "notify_restaurant_order_cancelled", new=AsyncMock(return_value=True)
        ) as mock_tg:
            msg = run_sync(
                replyhandler.cancel_customer_order(
                    sender_wa_number="2348147001660",
                    db=db,
                    auth="auth",
                    graph_url="http://graph",
                    message_text="please cancel order 2FY2AQA-1ZMTYGH",
                )
            )

            self.assertIn("2FY2AQA-1ZMTYGH", msg)
            self.assertIn("successfully cancelled", msg)
            self.assertIn("refund or wallet credit", msg)
            mock_tg.assert_awaited_once()
            self.assertEqual(mock_send.await_count, 2)

    def test_5_cancel_order_blocked_when_in_transit(self):
        in_transit_order = SimpleNamespace(
            order_number="2FY2AQA-1ZMTYGH",
            status="rider_accepted",
            delivery_progression_status="package_picked_up",
            package_image_id="FOOD_ORDER",
            payment_status="paid",
            paid_amount=3000,
            rider_wa_number="2348099999999",
            pickup_location_name="Madam G Restaurant, Lagos",
            sender_wa_number="2348147001660",
        )
        db = AsyncMock()
        db.execute = AsyncMock(return_value=FakeExecResult([in_transit_order]))

        with patch.object(replyhandler, "send_custom_message", new=AsyncMock()) as mock_send:
            msg = run_sync(
                replyhandler.cancel_customer_order(
                    sender_wa_number="2348147001660",
                    db=db,
                    auth="auth",
                    graph_url="http://graph",
                )
            )
            self.assertIn("Package Already in Transit", msg)
            mock_send.assert_awaited_once()

    def test_6_intent_classification_and_ai_context_with_food_order(self):
        with patch.dict("os.environ", {"GROQ_API_KEY": ""}, clear=False):
            self.assertEqual(
                run_sync(replyhandler.classify_message_intent("I am hungry, can I get jollof rice?")),
                "ORDER_FOOD",
            )
            self.assertEqual(
                run_sync(replyhandler.classify_message_intent("please cancel my order")),
                "CANCEL_ORDER",
            )
            self.assertEqual(
                run_sync(replyhandler.classify_message_intent("where is my food?")),
                "TRACK_ORDER",
            )
            self.assertEqual(
                run_sync(replyhandler.classify_message_intent("I want to change address")),
                "MODIFY_ORDER",
            )

        active_food = SimpleNamespace(
            order_number="2FY2AQA-1ZMTYGH",
            status="confirmed",
            delivery_progression_status=None,
            package_image_id="FOOD_ORDER",
            payment_status="pending_payment",
            customer_initial_offered_price="3000",
            pickup_location_name="Madam G Restaurant, Lagos",
            dropoff_location_name="14 Admiralty Way, Lekki",
            rider_wa_number=None,
            verification_code=None,
            package_description="Food Order from Madam G Restaurant | Rice & Beans Combo (x1)",
            sla_expires_by=None,
        )
        with patch.object(
            replyhandler,
            "get_active_order_for_customer_or_recipient",
            new=AsyncMock(return_value=active_food),
        ):
            ctx, order_obj = run_sync(
                replyhandler.build_order_context_for_ai("2348147001660", AsyncMock())
            )
            self.assertIsNotNone(order_obj)
            self.assertIn("Active Food Order #2FY2AQA-1ZMTYGH", ctx)
            self.assertIn("Payment: pending_payment", ctx)
            self.assertIn("Total: ₦3000", ctx)
            self.assertIn("Madam G Restaurant", ctx)
            self.assertIn("Rice & Beans Combo", ctx)

    def test_7_handle_text_message_cancel_food_order_edge_cases(self):
        # Ensure phrases like "cancel order food", "cancel my Madam G order", "hi please cancel my food order"
        # route directly to cancel_customer_order and NEVER trigger handle_food_order_request or send_default_template
        phrases = [
            "cancel",
            "cancel order",
            "cancel food order",
            "cancel order food",
            "cancel my Madam G order",
            "hi please cancel my food order",
        ]
        for phrase in phrases:
            with patch.object(replyhandler, "get_user_role", new=AsyncMock(return_value="customer")), \
                 patch.object(replyhandler, "cancel_customer_order", new=AsyncMock(return_value="cancelled")) as mock_cancel, \
                 patch.object(replyhandler, "handle_food_order_request", new=AsyncMock()) as mock_food, \
                 patch.object(replyhandler, "send_default_template", new=AsyncMock()) as mock_welcome:
                run_sync(
                    replyhandler.handle_text_message(
                        "2348147001660", phrase, "Ayomide", AsyncMock(), "auth", "http://graph"
                    )
                )
                mock_cancel.assert_awaited_once()
                mock_food.assert_not_awaited()
                mock_welcome.assert_not_awaited()

    def test_8_no_welcome_message_spam_during_chat_or_order(self):
        active_food = SimpleNamespace(
            order_number="2FY2AQA-1ZMTYGH",
            status="confirmed",
            delivery_progression_status=None,
            package_image_id="FOOD_ORDER",
            payment_status="pending_payment",
            customer_initial_offered_price="3000",
            pickup_location_name="Madam G Restaurant, Lagos",
            dropoff_location_name="14 Admiralty Way, Lekki",
            rider_wa_number=None,
            verification_code=None,
            package_description="Food Order from Madam G Restaurant | Rice & Beans Combo (x1)",
            sla_expires_by=None,
        )
        # Even if user says "hi I already paid" or "hello" while having an active order (or if Groq is unavailable),
        # send_default_template must NOT be called.
        db = AsyncMock()
        db.execute = AsyncMock(return_value=FakeExecResult([]))
        with patch.dict("os.environ", {"GROQ_API_KEY": ""}, clear=False), \
             patch.object(replyhandler, "get_user_role", new=AsyncMock(return_value="customer")), \
             patch.object(replyhandler, "get_active_ride", new=AsyncMock(return_value=active_food)), \
             patch.object(replyhandler, "get_active_rider_order", new=AsyncMock(return_value=None)), \
             patch.object(replyhandler, "build_order_context_for_ai", new=AsyncMock(return_value=("Active Food Order #2FY2AQA-1ZMTYGH", active_food))), \
             patch.object(replyhandler, "send_default_template", new=AsyncMock()) as mock_welcome, \
             patch.object(replyhandler, "send_custom_message", new=AsyncMock()) as mock_msg:
            run_sync(
                replyhandler.handle_text_message(
                    "2348147001660", "hi I already sent the money", "Ayomide", db, "auth", "http://graph"
                )
            )
            mock_welcome.assert_not_awaited()
            mock_msg.assert_awaited_once()
            self.assertIn("2FY2AQA-1ZMTYGH", mock_msg.call_args.args[1])

    def test_9_pack_menu_order_and_vertical_item_formatting(self):
        from routers.flow_endpoint import PACK_MENU_OPTIONS, PREDESIGNED_PACKS, format_cart_display
        from services.telegram_service import format_order_items_vertically

        # 1. Verify order type rearrangement
        ids = [opt["id"] for opt in PACK_MENU_OPTIONS]
        self.assertEqual(ids[0], "skip_to_custom")
        self.assertEqual(ids[1], "bulk_office_order")
        self.assertEqual(ids[2], "pack_mixed_special")
        self.assertEqual(ids[3], "pack_swallow_special")
        self.assertEqual(PREDESIGNED_PACKS["pack_swallow_special"]["price"], 1900)
        self.assertIn("2x Goat Meat", PREDESIGNED_PACKS["pack_swallow_special"]["description"])
        self.assertIn("White Rice & Beans", PREDESIGNED_PACKS["pack_fried_feast"]["description"])

        # 2. Verify vertical per-item formatting on customer review, restaurant, and rider views
        sample_cart = [
            {
                "pack_name": "Pack 1",
                "quantity": 1,
                "total_price": 27700,
                "items": [
                    "White Rice and Beans (₦1,300)",
                    "Vegetable (Efo Riro) (₦500)",
                    "2x Small Beef (₦400)",
                    "5x Goat Meat (₦2,500)",
                ],
                "note": "Extra hot",
            }
        ]
        cart_text, subtotal = format_cart_display(sample_cart)
        self.assertEqual(subtotal, 27700)
        expected_lines = [
            "📦 *Pack 1* (x1) — ₦27,700",
            "• White Rice and Beans — ₦1,300",
            "• Vegetable (Efo Riro) — ₦500",
            "• 2x Small Beef — ₦400",
            "• 5x Goat Meat — ₦2,500",
            "📝 _Note: Extra hot_",
        ]
        self.assertEqual(cart_text.splitlines(), expected_lines)

        # Restaurant view (vertical with prices on right)
        rest_view = format_order_items_vertically(cart_text, include_prices=True)
        self.assertEqual(rest_view.splitlines(), expected_lines)

        # Rider view (vertical without prices, no two items on the same horizontal line)
        rider_view = format_order_items_vertically(cart_text, include_prices=False)
        self.assertEqual(
            rider_view.splitlines(),
            [
                "📦 *Pack 1* (x1)",
                "• White Rice and Beans",
                "• Vegetable (Efo Riro)",
                "• 2x Small Beef",
                "• 5x Goat Meat",
                "📝 _Note: Extra hot_",
            ],
        )

    def test_10_generic_i_want_to_order_routes_by_state(self):
        db = AsyncMock()
        # Kogi user saying "I want to order" -> handle_food_order_request
        with patch.object(replyhandler, "get_user_role", new=AsyncMock(return_value="customer")), \
             patch.object(replyhandler, "get_user_state", new=AsyncMock(return_value="kogi")), \
             patch.object(replyhandler, "handle_food_order_request", new=AsyncMock()) as mock_food, \
             patch.object(replyhandler, "handle_package_order_request", new=AsyncMock()) as mock_pkg:
            run_sync(
                replyhandler.handle_text_message(
                    "2348137683692", "I want to order", "Ayomide Victor", db, "auth", "http://graph"
                )
            )
            mock_food.assert_awaited_once()
            mock_pkg.assert_not_awaited()

        # Lagos user saying "Hi, I would like to order" -> handle_package_order_request
        with patch.object(replyhandler, "get_user_role", new=AsyncMock(return_value="customer")), \
             patch.object(replyhandler, "get_user_state", new=AsyncMock(return_value="lagos")), \
             patch.object(replyhandler, "handle_food_order_request", new=AsyncMock()) as mock_food, \
             patch.object(replyhandler, "handle_package_order_request", new=AsyncMock()) as mock_pkg:
            run_sync(
                replyhandler.handle_text_message(
                    "2348137683692", "Hi, I would like to order", "Ayomide Victor", db, "auth", "http://graph"
                )
            )
            mock_pkg.assert_awaited_once()
            mock_food.assert_not_awaited()


if __name__ == "__main__":
    unittest.main(verbosity=2)
