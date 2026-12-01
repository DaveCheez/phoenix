from django.contrib import admin

from .models import (
    BuildAdditionAttempt,
    BuilderChoice,
    BuilderExclusion,
    BuilderOptionBinding,
    BuilderPrerequisite,
    CartFitting,
    CartItemBuild,
    VehicleFamily,
    VehicleRoofVariant,
    VehicleWheelbase,
)


class WheelbaseInline(admin.TabularInline):
    model = VehicleWheelbase
    extra = 0


class RoofInline(admin.TabularInline):
    model = VehicleRoofVariant
    extra = 0


class ChoiceInline(admin.TabularInline):
    model = BuilderChoice
    extra = 0
    fields = ("slug", "product", "mounting_area", "illustration_key", "published", "display_order")
    raw_id_fields = ("product",)


@admin.register(VehicleFamily)
class VehicleFamilyAdmin(admin.ModelAdmin):
    list_display = ("name", "slug", "make", "model", "year_from", "year_to", "published")
    list_filter = ("published",)
    inlines = (WheelbaseInline, RoofInline, ChoiceInline)


@admin.register(BuilderChoice)
class BuilderChoiceAdmin(admin.ModelAdmin):
    list_display = ("slug", "family", "mounting_area", "illustration_key", "published")
    list_filter = ("published", "mounting_area", "family")
    filter_horizontal = ("wheelbases", "roof_variants")
    raw_id_fields = ("product",)


@admin.register(BuilderPrerequisite)
class BuilderPrerequisiteAdmin(admin.ModelAdmin):
    list_display = ("choice", "group", "required_choice")
    raw_id_fields = ("choice", "required_choice")


@admin.register(BuilderOptionBinding)
class BuilderOptionBindingAdmin(admin.ModelAdmin):
    list_display = ("family", "dimension", "wheelbase", "roof_variant", "option_group", "option")
    list_filter = ("dimension", "family")
    raw_id_fields = ("wheelbase", "roof_variant", "option_group", "option")


@admin.register(BuilderExclusion)
class BuilderExclusionAdmin(admin.ModelAdmin):
    list_display = ("choice", "other_choice")
    raw_id_fields = ("choice", "other_choice")


@admin.register(CartFitting)
class CartFittingAdmin(admin.ModelAdmin):
    list_display = ("cart", "family", "wheelbase", "roof_variant")
    raw_id_fields = ("cart",)


@admin.register(CartItemBuild)
class CartItemBuildAdmin(admin.ModelAdmin):
    list_display = ("cart_item", "choice")
    raw_id_fields = ("cart_item",)


@admin.register(BuildAdditionAttempt)
class BuildAdditionAttemptAdmin(admin.ModelAdmin):
    list_display = ("guest_session", "idempotency_key", "created_at")
    readonly_fields = ("guest_session", "idempotency_key", "request_hash", "outcome", "created_at")

    def has_add_permission(self, request):
        return False
