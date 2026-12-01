"""Explicit, admin-editable builder fitment. Not a rules engine.

Prices stay on Product and ProductOption. A choice only points at those
records. Unpublished families and choices are omitted from the catalogue.
"""

from django.db import models

from cart.models import Cart, CartItem, GuestSession
from store.models import Product


class VehicleFamily(models.Model):
    slug = models.SlugField(max_length=80, unique=True)
    name = models.CharField(max_length=120)
    make = models.CharField(max_length=100)
    model = models.CharField(max_length=100)
    year_from = models.PositiveIntegerField()
    year_to = models.PositiveIntegerField()
    published = models.BooleanField(default=False)
    display_order = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ("display_order", "id")
        verbose_name_plural = "vehicle families"

    def __str__(self):
        return self.name


class VehicleWheelbase(models.Model):
    family = models.ForeignKey(
        VehicleFamily,
        on_delete=models.CASCADE,
        related_name="wheelbases",
    )
    code = models.SlugField(max_length=20)
    label = models.CharField(max_length=50)
    display_order = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ("display_order", "id")
        constraints = [
            models.UniqueConstraint(
                fields=("family", "code"),
                name="builder_wheelbase_family_code_uniq",
            ),
        ]

    def __str__(self):
        return f"{self.family} {self.label}"


class VehicleRoofVariant(models.Model):
    """Optional. A family with no rows does not ask the builder for a roof."""

    family = models.ForeignKey(
        VehicleFamily,
        on_delete=models.CASCADE,
        related_name="roof_variants",
    )
    slug = models.SlugField(max_length=40)
    label = models.CharField(max_length=80)
    display_order = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ("display_order", "id")
        constraints = [
            models.UniqueConstraint(
                fields=("family", "slug"),
                name="builder_roof_family_slug_uniq",
            ),
        ]

    def __str__(self):
        return f"{self.family} {self.label}"


class BuilderChoice(models.Model):
    ROOF = "roof"
    LEFT_REAR_DOOR = "left_rear_door"
    RIGHT_REAR_DOOR = "right_rear_door"
    STEPS = "steps"
    SIDE_LADDER = "side_ladder"
    MOUNTING_AREAS = [
        (ROOF, "Roof"),
        (LEFT_REAR_DOOR, "Left rear door"),
        (RIGHT_REAR_DOOR, "Right rear door"),
        (STEPS, "Steps"),
        (SIDE_LADDER, "Side ladder"),
    ]

    family = models.ForeignKey(
        VehicleFamily,
        on_delete=models.CASCADE,
        related_name="choices",
    )
    slug = models.SlugField(max_length=80, unique=True)
    product = models.ForeignKey(
        Product,
        on_delete=models.PROTECT,
        related_name="builder_choices",
    )
    mounting_area = models.CharField(max_length=32, choices=MOUNTING_AREAS)
    illustration_key = models.SlugField(max_length=80)
    published = models.BooleanField(default=False)
    wheelbases = models.ManyToManyField(VehicleWheelbase, related_name="choices")
    roof_variants = models.ManyToManyField(
        VehicleRoofVariant,
        blank=True,
        related_name="choices",
    )
    display_order = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ("display_order", "id")

    def __str__(self):
        return self.slug


class BuilderPrerequisite(models.Model):
    """One required alternative for a choice.

    Rows that share ``group`` are alternatives: one of them is enough.
    Every distinct group must be satisfied. The Sprinter side ladder uses
    a rack group and a steps group, so both are required.
    """

    choice = models.ForeignKey(
        BuilderChoice,
        on_delete=models.CASCADE,
        related_name="prerequisites",
    )
    required_choice = models.ForeignKey(
        BuilderChoice,
        on_delete=models.CASCADE,
        related_name="required_by",
    )
    group = models.SlugField(max_length=40)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("choice", "required_choice"),
                name="builder_prerequisite_choice_uniq",
            ),
        ]

    def __str__(self):
        return f"{self.choice} needs {self.required_choice}"


class BuilderOptionBinding(models.Model):
    """One product option supplied by the selected vehicle context.

    The row names the family dimension, the option group on one product, and
    the exact option in that group. Another product needs its own row, even
    when the option names match. Quote and add-build read these rows and do
    not match labels or option ids across products.
    """

    VEHICLE = "vehicle"
    WHEELBASE = "wheelbase"
    ROOF = "roof"
    DIMENSIONS = [
        (VEHICLE, "Vehicle"),
        (WHEELBASE, "Wheelbase"),
        (ROOF, "Roof height"),
    ]

    family = models.ForeignKey(
        VehicleFamily,
        on_delete=models.CASCADE,
        related_name="option_bindings",
    )
    dimension = models.CharField(max_length=20, choices=DIMENSIONS)
    wheelbase = models.ForeignKey(
        VehicleWheelbase,
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name="option_bindings",
    )
    roof_variant = models.ForeignKey(
        VehicleRoofVariant,
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name="option_bindings",
    )
    option_group = models.ForeignKey(
        "store.ProductOptionGroup",
        on_delete=models.PROTECT,
        related_name="builder_bindings",
    )
    option = models.ForeignKey(
        "store.ProductOption",
        on_delete=models.PROTECT,
        related_name="builder_option_bindings",
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("option_group", "family"),
                condition=models.Q(dimension="vehicle"),
                name="builder_option_binding_vehicle_uniq",
            ),
            models.UniqueConstraint(
                fields=("option_group", "wheelbase"),
                condition=models.Q(dimension="wheelbase"),
                name="builder_option_binding_wheelbase_uniq",
            ),
            models.UniqueConstraint(
                fields=("option_group", "roof_variant"),
                condition=models.Q(dimension="roof"),
                name="builder_option_binding_roof_uniq",
            ),
            models.CheckConstraint(
                check=(
                    models.Q(
                        dimension="vehicle",
                        wheelbase__isnull=True,
                        roof_variant__isnull=True,
                    )
                    | models.Q(
                        dimension="wheelbase",
                        wheelbase__isnull=False,
                        roof_variant__isnull=True,
                    )
                    | models.Q(
                        dimension="roof",
                        wheelbase__isnull=True,
                        roof_variant__isnull=False,
                    )
                ),
                name="builder_option_binding_dimension_shape",
            ),
        ]

    def clean(self):
        from django.core.exceptions import ValidationError

        errors = {}
        if self.dimension == self.VEHICLE:
            if self.wheelbase_id or self.roof_variant_id:
                errors["dimension"] = "A vehicle binding stands on its own."
        elif self.dimension == self.WHEELBASE:
            if not self.wheelbase_id or self.roof_variant_id:
                errors["wheelbase"] = "Choose the wheelbase this option represents."
            elif self.wheelbase.family_id != self.family_id:
                errors["wheelbase"] = "Choose a wheelbase from this vehicle family."
        elif self.dimension == self.ROOF:
            if not self.roof_variant_id or self.wheelbase_id:
                errors["roof_variant"] = "Choose the roof height this option represents."
            elif self.roof_variant.family_id != self.family_id:
                errors["roof_variant"] = "Choose a roof height from this vehicle family."
        else:
            errors["dimension"] = "Choose vehicle, wheelbase, or roof height."
        if self.option_id and self.option_group_id and self.option.group_id != self.option_group_id:
            errors["option"] = "Choose an option from the selected group."
        if errors:
            raise ValidationError(errors)

    def __str__(self):
        return f"{self.family} {self.dimension} {self.option}"


class BuilderExclusion(models.Model):
    """An extra pair that cannot be selected together.

    Choices in the same mounting area are already exclusive. This row is
    for a pair that crosses areas.
    """

    choice = models.ForeignKey(
        BuilderChoice,
        on_delete=models.CASCADE,
        related_name="exclusions",
    )
    other_choice = models.ForeignKey(
        BuilderChoice,
        on_delete=models.CASCADE,
        related_name="excluded_by",
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("choice", "other_choice"),
                name="builder_exclusion_pair_uniq",
            ),
        ]

    def __str__(self):
        return f"{self.choice} excludes {self.other_choice}"


class CartFitting(models.Model):
    """The one vehicle this basket is being built for. Absent on ordinary carts."""

    cart = models.OneToOneField(
        Cart,
        on_delete=models.CASCADE,
        related_name="fitting",
    )
    family = models.ForeignKey(VehicleFamily, on_delete=models.PROTECT)
    wheelbase = models.ForeignKey(VehicleWheelbase, on_delete=models.PROTECT)
    roof_variant = models.ForeignKey(
        VehicleRoofVariant,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
    )

    def __str__(self):
        return f"{self.family} {self.wheelbase}"


class CartItemBuild(models.Model):
    """Marks a basket line that was added as a builder choice."""

    cart_item = models.OneToOneField(
        CartItem,
        on_delete=models.CASCADE,
        related_name="build_selection",
    )
    choice = models.ForeignKey(BuilderChoice, on_delete=models.PROTECT)

    def __str__(self):
        return self.choice.slug


class BuildAdditionAttempt(models.Model):
    """One guest's recorded add-build. A replay returns this outcome."""

    guest_session = models.ForeignKey(
        GuestSession,
        on_delete=models.PROTECT,
        related_name="build_addition_attempts",
    )
    idempotency_key = models.CharField(max_length=80)
    request_hash = models.CharField(max_length=64, editable=False)
    outcome = models.JSONField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("guest_session", "idempotency_key"),
                name="build_addition_guest_key_uniq",
            ),
        ]
